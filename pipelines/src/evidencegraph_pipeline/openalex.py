from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import polars as pl
from pydantic import ValidationError

from evidencegraph_pipeline.normalization import OpenAlexWork, normalize_work

API_URL = "https://api.openalex.org/works"
SELECT = (
    "id,updated_date,doi,title,publication_year,type,cited_by_count,"
    "ids,"
    "authorships,primary_location,open_access,is_retracted,has_fulltext,"
    "referenced_works,abstract_inverted_index,topics"
)


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=False, sort_keys=True, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _atomic_bytes(path: Path, value: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(value)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


async def _fetch_page(
    client: httpx.AsyncClient, params: dict[str, str]
) -> httpx.Response:
    last_error: Exception | None = None
    for attempt in range(5):
        try:
            response = await client.get(API_URL, params=params)
            if response.status_code == 429 or response.status_code >= 500:
                if attempt == 4:
                    response.raise_for_status()
                retry_after = response.headers.get("Retry-After")
                try:
                    delay = (
                        max(0.0, min(float(retry_after), 30.0))
                        if retry_after
                        else min(2**attempt, 16)
                    )
                except ValueError:
                    delay = min(2**attempt, 16)
                await asyncio.sleep(delay)
                continue
            response.raise_for_status()
            return response
        except httpx.HTTPError as error:
            last_error = error
            if attempt == 4:
                raise
            await asyncio.sleep(min(2**attempt, 16))
    raise RuntimeError("OpenAlex request failed after retries") from last_error


def _digest(path: Path) -> str:
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def _atomic_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            for record in records:
                output.write(
                    json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                )
                output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _atomic_parquet(path: Path, records: list[dict[str, Any]]) -> None:
    temp_path = path.with_name(f".{path.stem}.tmp.parquet")
    pl.DataFrame(records, infer_schema_length=None).write_parquet(
        temp_path, compression="zstd"
    )
    os.replace(temp_path, path)


async def ingest_openalex(
    *,
    query: str,
    output: Path,
    max_records: int,
    per_page: int,
    request_delay: float,
    resume: bool,
) -> dict[str, Any]:
    if not query.strip():
        raise ValueError("Search query must not be empty.")
    if not 1 <= per_page <= 100:
        raise ValueError("per_page must be between 1 and 100.")
    if max_records < 1:
        raise ValueError("max_records must be at least 1.")
    api_key = os.environ.get("OPENALEX_API_KEY")
    if max_records > per_page and not api_key:
        raise ValueError(
            "OPENALEX_API_KEY is required to fetch more than the first API page. "
            "Set it in the environment or request at most --per-page records."
        )

    output.mkdir(parents=True, exist_ok=True)
    checkpoint_path = output / "checkpoint.json"
    manifest_path = output / "manifest.json"
    if checkpoint_path.exists() and not resume:
        raise FileExistsError(
            f"{checkpoint_path} exists; pass --resume or choose a new output directory"
        )
    if not resume and any(output.glob("raw-*.json")):
        raise FileExistsError(
            f"{output} already contains raw pages; choose a new output directory"
        )

    if resume and checkpoint_path.exists():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if (
            checkpoint.get("query") != query
            or checkpoint.get("max_records") != max_records
            or checkpoint.get("per_page") != per_page
        ):
            raise ValueError(
                "Resume configuration differs from the saved query, record limit, or page size."
            )
        cursor = checkpoint["next_cursor"]
        page_number = checkpoint["next_page"]
        record_count = checkpoint["record_count"]
        valid_count = checkpoint["valid_count"]
        invalid_count = checkpoint["invalid_count"]
        complete = checkpoint["complete"]
        dataset_release_id = checkpoint["dataset_release_id"]
        run_started = checkpoint["retrieved_at_started"]
    else:
        cursor = "*"
        page_number = 1
        record_count = 0
        valid_count = 0
        invalid_count = 0
        complete = False
        run_started = datetime.now(UTC).isoformat()
        dataset_release_id = f"openalex-api-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"

    headers = {"User-Agent": "EvidenceGraph/0.1 (OpenAlex metadata acquisition)"}
    params_base = {"search": query.strip(), "per_page": str(per_page), "select": SELECT}
    if api_key:
        params_base["api_key"] = api_key
    if mailto := os.environ.get("OPENALEX_MAILTO"):
        params_base["mailto"] = mailto

    async with httpx.AsyncClient(timeout=httpx.Timeout(30), headers=headers) as client:
        while record_count < max_records and not complete:
            params = {**params_base, "cursor": cursor}
            response = await _fetch_page(client, params)
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(
                payload.get("results"), list
            ):
                raise TypeError("OpenAlex response did not contain a results list.")
            raw_page_path = output / f"raw-{page_number:06d}.json"
            normalized_path = output / f"normalized-{page_number:06d}.jsonl"
            parquet_path = output / f"normalized-{page_number:06d}.parquet"
            _atomic_bytes(raw_page_path, response.content)
            normalized_records: list[dict[str, Any]] = []
            quarantined_records: list[dict[str, Any]] = []
            selected = payload["results"][: max_records - record_count]
            for record_index, source_record in enumerate(selected):
                if not isinstance(source_record, dict):
                    quarantined_records.append(
                        {
                            "page": page_number,
                            "record_index": record_index,
                            "reason": "record is not a JSON object",
                        }
                    )
                    continue
                try:
                    normalized_records.append(
                        normalize_work(OpenAlexWork.model_validate(source_record))
                    )
                except ValidationError as error:
                    quarantined_records.append(
                        {
                            "page": page_number,
                            "record_index": record_index,
                            "source_id": source_record.get("id"),
                            "reason": str(error),
                        }
                    )

            _atomic_jsonl(normalized_path, normalized_records)
            _atomic_parquet(parquet_path, normalized_records)
            _atomic_jsonl(
                output / f"quarantine-{page_number:06d}.jsonl", quarantined_records
            )
            record_count += len(selected)
            valid_count += len(normalized_records)
            invalid_count += len(quarantined_records)
            next_cursor = (payload.get("meta") or {}).get("next_cursor")
            complete = record_count >= max_records or not next_cursor
            cursor = next_cursor or ""
            page_number += 1
            checkpoint = {
                "query": query,
                "max_records": max_records,
                "per_page": per_page,
                "next_cursor": cursor,
                "next_page": page_number,
                "record_count": record_count,
                "valid_count": valid_count,
                "invalid_count": invalid_count,
                "complete": complete,
                "dataset_release_id": dataset_release_id,
                "retrieved_at_started": run_started,
            }
            _atomic_json(checkpoint_path, checkpoint)
            if not complete and request_delay > 0:
                await asyncio.sleep(request_delay)

    raw_pages = sorted(output.glob("raw-*.json"))
    normalized_pages = sorted(output.glob("normalized-*.jsonl"))
    parquet_pages = sorted(output.glob("normalized-*.parquet"))
    manifest = {
        "source": "OpenAlex Works API",
        "source_release": "API response at acquisition time",
        "dataset_release_id": dataset_release_id,
        "query": query.strip(),
        "retrieved_at_started": run_started,
        "retrieved_at_completed": datetime.now(UTC).isoformat(),
        "requested_records": max_records,
        "records_received": record_count,
        "records_normalized": valid_count,
        "records_quarantined": invalid_count,
        "data_license": "CC0 for OpenAlex data; source-specific licensing still applies to non-OpenAlex material.",
        "pages": [
            {"path": page.name, "sha256": _digest(page), "bytes": page.stat().st_size}
            for page in raw_pages
        ],
        "normalized_pages": [
            {"path": page.name, "sha256": _digest(page), "bytes": page.stat().st_size}
            for page in normalized_pages
        ],
        "parquet_pages": [
            {"path": page.name, "sha256": _digest(page), "bytes": page.stat().st_size}
            for page in parquet_pages
        ],
        "complete": complete,
        "provenance_note": "Raw API response pages are retained unchanged. Normalized records retain OpenAlex IDs; the generated internal ID is source-scoped and does not assert cross-provider entity resolution.",
    }
    _atomic_json(manifest_path, manifest)
    return manifest
