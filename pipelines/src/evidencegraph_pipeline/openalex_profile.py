from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from pydantic import ValidationError

from evidencegraph_pipeline.normalization import OpenAlexWork, normalize_work
from evidencegraph_pipeline.openalex import (
    SELECT,
    _atomic_bytes,
    _atomic_json,
    _atomic_jsonl,
    _atomic_parquet,
    _digest,
    _fetch_page,
)
from evidencegraph_pipeline.profiles import batched, load_profile, selection_filter


def _write_normalized_page(
    directory: Path,
    page_number: int,
    source_records: list[dict[str, Any]],
    seen_ids: set[str],
) -> tuple[int, int]:
    normalized: list[dict[str, Any]] = []
    quarantined: list[dict[str, Any]] = []
    duplicate_count = 0
    for index, record in enumerate(source_records):
        if not isinstance(record, dict):
            quarantined.append(
                {
                    "page": page_number,
                    "record_index": index,
                    "reason": "record is not a JSON object",
                }
            )
            continue
        try:
            work = OpenAlexWork.model_validate(record)
            if work.id in seen_ids:
                duplicate_count += 1
                continue
            seen_ids.add(work.id)
            normalized.append(normalize_work(work))
        except ValidationError as error:
            quarantined.append(
                {
                    "page": page_number,
                    "record_index": index,
                    "source_id": record.get("id"),
                    "reason": str(error),
                }
            )
    _atomic_jsonl(directory / f"normalized-{page_number:06d}.jsonl", normalized)
    _atomic_parquet(directory / f"normalized-{page_number:06d}.parquet", normalized)
    _atomic_jsonl(directory / f"quarantine-{page_number:06d}.jsonl", quarantined)
    return len(normalized), len(quarantined)


def _copy_parent_release(
    parent: Path, staging: Path, seen_ids: set[str]
) -> tuple[str, int, int, int, int]:
    manifest_path = parent / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Incremental base has no manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("source") != "OpenAlex Works API" or not manifest.get("complete"):
        raise ValueError(
            "Incremental expansion requires a completed OpenAlex API release."
        )
    release_id = manifest.get("dataset_release_id")
    if not isinstance(release_id, str) or not release_id:
        raise ValueError("Incremental base manifest has no release identifier.")
    inherited = 0
    for index, entry in enumerate(manifest.get("normalized_pages", []), start=1):
        source_path = parent / entry["path"]
        if not source_path.is_file() or _digest(source_path) != entry.get("sha256"):
            raise ValueError(
                f"Incremental base artifact is missing or has a checksum mismatch: {source_path}"
            )
        target_path = staging / f"normalized-base-{index:06d}.jsonl"
        shutil.copyfile(source_path, target_path)
        with target_path.open(encoding="utf-8") as source:
            for line in source:
                if line.strip():
                    record = json.loads(line)
                    source_id = record.get("source_id")
                    if isinstance(source_id, str):
                        seen_ids.add(source_id)
                    inherited += 1
    for index, entry in enumerate(manifest.get("pages", []), start=1):
        source_path = parent / entry["path"]
        if not source_path.is_file() or _digest(source_path) != entry.get("sha256"):
            raise ValueError(
                f"Incremental base raw artifact is missing or has a checksum mismatch: {source_path}"
            )
        shutil.copyfile(source_path, staging / f"raw-base-{index:06d}.json")
    for artifact_key, prefix, suffix in (
        ("parquet_pages", "normalized-base", ".parquet"),
        ("quarantine_pages", "quarantine-base", ".jsonl"),
    ):
        for index, entry in enumerate(manifest.get(artifact_key, []), start=1):
            source_path = parent / entry["path"]
            if not source_path.is_file() or _digest(source_path) != entry.get("sha256"):
                raise ValueError(
                    f"Incremental base artifact is missing or has a checksum mismatch: {source_path}"
                )
            shutil.copyfile(source_path, staging / f"{prefix}-{index:06d}{suffix}")
    return (
        release_id,
        inherited,
        int(manifest.get("records_received", 0)),
        int(manifest.get("records_quarantined", 0)),
        int(manifest.get("duplicate_records_skipped", 0)),
    )


async def ingest_openalex_profile(
    *,
    config_path: Path,
    output: Path,
    extend_from: Path | None = None,
) -> dict[str, Any]:
    profile, canonical_profile = load_profile(config_path)
    if output.exists():
        raise FileExistsError(
            f"Output already exists: {output}. Choose a new release directory."
        )
    if extend_from and extend_from.resolve() == output.resolve():
        raise ValueError(
            "An incremental release must use a different output directory."
        )
    explicit_doi_count = len(profile.dois)
    explicit_seed_count = len(profile.seed_works)
    if explicit_doi_count + explicit_seed_count > profile.max_records:
        raise ValueError(
            "max_records must be at least the number of explicitly requested DOIs and seed works."
        )
    api_key = os.environ.get("OPENALEX_API_KEY")
    if profile.max_records > profile.per_page and not api_key:
        raise ValueError(
            "OPENALEX_API_KEY is required when a profile can request more than one API page."
        )

    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    )
    try:
        run_started = datetime.now(UTC).isoformat()
        seen_ids: set[str] = set()
        base_release_id: str | None = None
        inherited_count = 0
        inherited_received = inherited_quarantined = inherited_duplicates = 0
        if extend_from:
            (
                base_release_id,
                inherited_count,
                inherited_received,
                inherited_quarantined,
                inherited_duplicates,
            ) = _copy_parent_release(extend_from, staging, seen_ids)

        page_number = 0
        record_count = 0
        raw_record_count = 0
        invalid_count = 0
        duplicates = 0
        source_seed_records: list[dict[str, Any]] = []
        plans: list[dict[str, Any]] = []
        headers = {"User-Agent": "EvidenceGraph/0.1 (OpenAlex metadata acquisition)"}
        params_base = {"per_page": str(profile.per_page), "select": SELECT}
        if api_key:
            params_base["api_key"] = api_key
        if mailto := os.environ.get("OPENALEX_MAILTO"):
            params_base["mailto"] = mailto

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30), headers=headers
        ) as client:

            async def acquire(
                params: dict[str, str], label: str, *, seeds: bool = False
            ) -> None:
                nonlocal \
                    page_number, \
                    record_count, \
                    raw_record_count, \
                    invalid_count, \
                    duplicates
                cursor = "*"
                request_records = 0
                while record_count < profile.max_records:
                    request_params = {**params_base, **params, "cursor": cursor}
                    remaining = profile.max_records - record_count
                    request_params["per_page"] = str(min(profile.per_page, remaining))
                    if profile.sample_seed is not None and label in (
                        "query and topic/year subset",
                        "works citing seeds",
                    ):
                        request_params["sample"] = str(remaining)
                        request_params["seed"] = str(profile.sample_seed)
                    response = await _fetch_page(client, request_params)
                    payload = response.json()
                    if not isinstance(payload, dict) or not isinstance(
                        payload.get("results"), list
                    ):
                        raise TypeError(
                            "OpenAlex response did not contain a results list."
                        )
                    records = payload["results"]
                    raw_record_count += len(records)
                    page_number += 1
                    _atomic_bytes(
                        staging / f"raw-{page_number:06d}.json", response.content
                    )
                    added, quarantined = _write_normalized_page(
                        staging, page_number, records, seen_ids
                    )
                    if seeds:
                        source_seed_records.extend(
                            record for record in records if isinstance(record, dict)
                        )
                    record_count += added
                    request_records += len(records)
                    invalid_count += quarantined
                    duplicates += max(0, len(records) - added - quarantined)
                    plans.append(
                        {
                            "selection": label,
                            "page": page_number,
                            "records_received": len(records),
                            "records_added": added,
                        }
                    )
                    next_cursor = (payload.get("meta") or {}).get("next_cursor")
                    if (
                        not next_cursor
                        or not records
                        or request_records >= profile.max_records
                    ):
                        break
                    cursor = str(next_cursor)
                    if profile.request_delay:
                        await asyncio.sleep(profile.request_delay)

            seed_openalex = [
                value for value in profile.seed_works if value.startswith("W")
            ]
            seed_dois = [
                value for value in profile.seed_works if value.startswith("10.")
            ]
            if seed_openalex:
                for chunk in batched(seed_openalex):
                    if record_count >= profile.max_records:
                        break
                    await acquire(
                        {"filter": f"openalex:{'|'.join(chunk)}"},
                        "seed works",
                        seeds=True,
                    )
            if seed_dois:
                for chunk in batched(seed_dois):
                    if record_count >= profile.max_records:
                        break
                    dois = "|".join(f"https://doi.org/{doi}" for doi in chunk)
                    await acquire(
                        {"filter": f"doi:{dois}"}, "seed works by DOI", seeds=True
                    )

            imported_dois = profile.dois
            for chunk in batched(imported_dois):
                if record_count >= profile.max_records:
                    break
                dois = "|".join(f"https://doi.org/{doi}" for doi in chunk)
                await acquire({"filter": f"doi:{dois}"}, "DOI list")

            if profile.include_references and source_seed_records:
                reference_ids = list(
                    dict.fromkeys(
                        target
                        for record in source_seed_records
                        for target in record.get("referenced_works", [])
                        if isinstance(target, str)
                    )
                )
                normalized_references = [
                    value.rstrip("/").rsplit("/", 1)[-1] for value in reference_ids
                ]
                for chunk in batched(normalized_references):
                    if record_count >= profile.max_records:
                        break
                    await acquire(
                        {"filter": f"openalex:{'|'.join(chunk)}"}, "seed references"
                    )

            if (
                profile.include_citing_works
                and source_seed_records
                and record_count < profile.max_records
            ):
                seed_ids = list(
                    dict.fromkeys(
                        record.get("id", "").rstrip("/").rsplit("/", 1)[-1]
                        for record in source_seed_records
                        if isinstance(record.get("id"), str)
                    )
                )
                for chunk in batched(seed_ids):
                    if record_count >= profile.max_records:
                        break
                    await acquire(
                        {
                            "filter": f"cites:{'|'.join(chunk)}",
                            "sort": "cited_by_count:desc",
                        },
                        "works citing seeds",
                    )

            query_filter = selection_filter(profile)
            if (profile.query or query_filter) and record_count < profile.max_records:
                query_params: dict[str, str] = {}
                if profile.query:
                    query_params["search"] = profile.query
                if query_filter:
                    query_params["filter"] = query_filter
                if profile.sample_seed is None:
                    query_params["sort"] = (
                        "relevance_score:desc"
                        if profile.query
                        else "publication_date:desc"
                    )
                await acquire(query_params, "query and topic/year subset")

        release_id = f"openalex-profile-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
        raw_pages = sorted(staging.glob("raw-*.json"))
        normalized_pages = sorted(staging.glob("normalized-*.jsonl"))
        parquet_pages = sorted(staging.glob("normalized-*.parquet"))
        quarantine_pages = sorted(staging.glob("quarantine-*.jsonl"))
        manifest = {
            "source": "OpenAlex Works API",
            "source_release": "API response at acquisition time",
            "dataset_release_id": release_id,
            "profile": canonical_profile,
            "profile_plans": plans,
            "incremental_base_release_id": base_release_id,
            "incremental_records_inherited": inherited_count,
            "retrieved_at_started": run_started,
            "retrieved_at_completed": datetime.now(UTC).isoformat(),
            "requested_records": profile.max_records,
            "records_received": raw_record_count + inherited_received,
            "records_normalized": record_count + inherited_count,
            "records_quarantined": invalid_count + inherited_quarantined,
            "duplicate_records_skipped": duplicates + inherited_duplicates,
            "data_license": "OpenAlex data is CC0. Imported records retain their source IDs and retrieval lineage.",
            "pages": [
                {
                    "path": page.name,
                    "sha256": _digest(page),
                    "bytes": page.stat().st_size,
                }
                for page in raw_pages
            ],
            "normalized_pages": [
                {
                    "path": page.name,
                    "sha256": _digest(page),
                    "bytes": page.stat().st_size,
                }
                for page in normalized_pages
            ],
            "parquet_pages": [
                {
                    "path": page.name,
                    "sha256": _digest(page),
                    "bytes": page.stat().st_size,
                }
                for page in parquet_pages
            ],
            "quarantine_pages": [
                {
                    "path": page.name,
                    "sha256": _digest(page),
                    "bytes": page.stat().st_size,
                }
                for page in quarantine_pages
            ],
            "complete": True,
            "provenance_note": "Raw OpenAlex response pages are retained unchanged. Normalized records retain OpenAlex source IDs. A child profile release republishes its verified parent records together with the new profile selection.",
        }
        _atomic_json(staging / "manifest.json", manifest)
        os.replace(staging, output)
        return manifest
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
