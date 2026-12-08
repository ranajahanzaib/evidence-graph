from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from pydantic import ValidationError

from evidencegraph_pipeline.normalization import OpenAlexWork, normalize_work
from evidencegraph_pipeline.openalex import _atomic_json, _digest

MANIFEST_URL = "https://openalex.s3.amazonaws.com/data/jsonl/manifest.json"
MAX_RECORD_BYTES = 64 * 1024 * 1024
MAX_FILES = 10
MAX_OUTPUT_RECORDS = 100_000
MAX_REFERENCE_OBSERVATIONS = 10_000_000


def _manifest_files(manifest: dict[str, Any], entity: str) -> list[dict[str, Any]]:
    entities = manifest.get("entities")
    if isinstance(entities, list):
        for item in entities:
            if isinstance(item, dict) and item.get("entity") == entity:
                files = item.get("files")
                if isinstance(files, list):
                    if not all(isinstance(entry, dict) for entry in files):
                        raise ValueError(
                            f"Snapshot {entity!r} manifest contains a malformed file entry."
                        )
                    return files
    if manifest.get("entity") == entity and isinstance(manifest.get("files"), list):
        files = manifest["files"]
        if not all(isinstance(entry, dict) for entry in files):
            raise ValueError(
                f"Snapshot {entity!r} manifest contains a malformed file entry."
            )
        return files
    raise ValueError(f"Snapshot manifest does not contain the {entity!r} entity.")


def _file_url(entry: dict[str, Any]) -> str:
    value = entry.get("url")
    if not isinstance(value, str):
        raise TypeError("Snapshot manifest contains a file without a URL.")
    if value.startswith("s3://openalex/"):
        result = "https://openalex.s3.amazonaws.com/" + value.removeprefix(
            "s3://openalex/"
        )
    else:
        parsed = urlparse(value)
        if parsed.scheme != "https" or parsed.netloc != "openalex.s3.amazonaws.com":
            raise ValueError(
                "Snapshot manifest file URLs must point to the public OpenAlex bucket."
            )
        result = value
    parsed_result = urlparse(result)
    if "/data/jsonl/" not in parsed_result.path or not parsed_result.path.endswith(
        ".gz"
    ):
        raise ValueError("Only gzip JSON Lines snapshot parts are supported.")
    return result


def _selected_files(
    manifest: dict[str, Any], *, entity: str, offset: int, limit: int
) -> list[dict[str, Any]]:
    if offset < 0 or not 1 <= limit <= MAX_FILES:
        raise ValueError(
            f"file offset must be nonnegative and file limit must be 1-{MAX_FILES}."
        )
    files = sorted(_manifest_files(manifest, entity), key=lambda item: _file_url(item))
    selected = files[offset : offset + limit]
    if not selected:
        raise ValueError(
            f"No snapshot {entity} files fall within the requested file range."
        )
    return selected


def _openalex_id(value: Any, prefix: str = "W") -> str | None:
    if not isinstance(value, str):
        return None
    candidate = value.strip().rstrip("/").rsplit("/", 1)[-1]
    return (
        candidate.upper()
        if re.fullmatch(re.escape(prefix) + r"\d+", candidate, flags=re.IGNORECASE)
        else None
    )


def _matches(
    record: dict[str, Any],
    *,
    topic_ids: set[str],
    discipline_ids: set[str],
    from_year: int | None,
    to_year: int | None,
) -> bool:
    if from_year is not None or to_year is not None:
        year = record.get("publication_year")
        if not isinstance(year, int) or isinstance(year, bool):
            return False
        if from_year is not None and year < from_year:
            return False
        if to_year is not None and year > to_year:
            return False
    if topic_ids:
        topics = record.get("topics") or []
        primary = record.get("primary_topic") or {}
        ids = {
            _openalex_id(topic.get("id"), "T")
            for topic in topics
            if isinstance(topic, dict)
        }
        if isinstance(primary, dict):
            ids.add(_openalex_id(primary.get("id"), "T"))
        if not ids.intersection(topic_ids):
            return False
    if discipline_ids:
        primary = record.get("primary_topic") or {}
        field = primary.get("field") or {} if isinstance(primary, dict) else {}
        field_id = (
            _openalex_id(field.get("id"), "F") if isinstance(field, dict) else None
        )
        if field_id not in discipline_ids:
            return False
    return True


def _stable_sample_key(seed: int, source_id: str) -> str:
    return hashlib.sha256(f"{seed}:{source_id}".encode()).hexdigest()


async def _load_manifest(
    client: httpx.AsyncClient, path: Path | None
) -> tuple[dict[str, Any], bytes, str]:
    if path is not None:
        raw = path.read_bytes()
    else:
        response = await client.get(MANIFEST_URL)
        response.raise_for_status()
        raw = response.content
    manifest = json.loads(raw)
    if not isinstance(manifest, dict):
        raise TypeError("Snapshot manifest must be a JSON object.")
    if manifest.get("format") not in (None, "jsonl"):
        raise ValueError("Only the OpenAlex JSON Lines snapshot format is supported.")
    if _release_date(manifest) is None:
        raise ValueError("Snapshot manifest does not identify its release date.")
    return manifest, raw, hashlib.sha256(raw).hexdigest()


def _release_date(manifest: dict[str, Any]) -> str | None:
    value = manifest.get("date") or (manifest.get("meta") or {}).get("date")
    if isinstance(value, str) and value:
        return value
    for item in manifest.get("entities") or []:
        if isinstance(item, dict) and item.get("entity") == "works":
            value = item.get("date") or (item.get("meta") or {}).get("date")
            if isinstance(value, str) and value:
                return value
    return None


async def _download_file(
    client: httpx.AsyncClient,
    url: str,
    destination: Path,
    expected_bytes: int | None,
) -> dict[str, Any]:
    partial = destination.with_suffix(destination.suffix + ".part")
    state_path = destination.with_suffix(destination.suffix + ".download.json")
    state = json.loads(state_path.read_text()) if state_path.is_file() else {}
    offset = partial.stat().st_size if partial.is_file() else 0
    if state.get("url") != url or (expected_bytes and offset > expected_bytes):
        partial.unlink(missing_ok=True)
        state = {}
        offset = 0
    if expected_bytes is not None and offset == expected_bytes and offset > 0:
        if state.get("etag"):
            head = await client.head(url)
            head.raise_for_status()
            if head.headers.get("ETag") == state["etag"] and head.headers.get(
                "Content-Length"
            ) == str(expected_bytes):
                digest = _digest(partial)
                os.replace(partial, destination)
                state_path.unlink(missing_ok=True)
                return {
                    "url": url,
                    "bytes": expected_bytes,
                    "sha256": digest,
                    "etag": state.get("etag"),
                }
        partial.unlink(missing_ok=True)
        state_path.unlink(missing_ok=True)
        offset = 0
        state = {}
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    if offset and state.get("etag"):
        headers["If-Range"] = state["etag"]
    async with client.stream("GET", url, headers=headers) as response:
        if offset and response.status_code != 206:
            partial.unlink(missing_ok=True)
            offset = 0
            if response.status_code != 200:
                response.raise_for_status()
        else:
            response.raise_for_status()
        mode = "ab" if offset and response.status_code == 206 else "wb"
        etag = response.headers.get("ETag")
        state = {"url": url, "etag": etag, "expected_bytes": expected_bytes}
        _atomic_json(state_path, state)
        with partial.open(mode) as output:
            async for chunk in response.aiter_raw(1024 * 1024):
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())
    actual_bytes = partial.stat().st_size
    if expected_bytes is not None and actual_bytes != expected_bytes:
        raise ValueError(
            f"Snapshot file size mismatch for {url}: expected {expected_bytes}, got {actual_bytes}."
        )
    digest = _digest(partial)
    os.replace(partial, destination)
    state_path.unlink(missing_ok=True)
    return {
        "url": url,
        "bytes": actual_bytes,
        "sha256": digest,
        "etag": state.get("etag"),
    }


def _read_gzip_lines(path: Path):
    with gzip.open(path, "rb") as source:
        line_number = 0
        while line := source.readline(MAX_RECORD_BYTES + 1):
            line_number += 1
            if len(line) > MAX_RECORD_BYTES and not line.endswith(b"\n"):
                while chunk := source.readline(MAX_RECORD_BYTES + 1):
                    if chunk.endswith(b"\n"):
                        break
                yield line_number, None, "record exceeds 64 MiB processing limit"
                continue
            try:
                value = json.loads(line)
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                yield line_number, None, f"invalid JSON: {error}"
                continue
            if not isinstance(value, dict):
                yield line_number, None, "record is not a JSON object"
                continue
            yield line_number, value, None


def _create_state_db(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA synchronous=FULL")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS works (source_id TEXT PRIMARY KEY, sample_key TEXT NOT NULL, record TEXT NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS processed_files (url TEXT PRIMARY KEY, sha256 TEXT NOT NULL, records_received INTEGER NOT NULL, records_normalized INTEGER NOT NULL, records_quarantined INTEGER NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS references_by_work (source_id TEXT NOT NULL, target_id TEXT NOT NULL, PRIMARY KEY(source_id, target_id))"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS processed_reference_files (url TEXT PRIMARY KEY, sha256 TEXT NOT NULL, records_received INTEGER NOT NULL, records_quarantined INTEGER NOT NULL)"
    )
    return connection


def _insert_reference_pairs(
    connection: sqlite3.Connection,
    rows,
    reference_count: int,
) -> int:
    cursor = connection.executemany(
        "INSERT OR IGNORE INTO references_by_work VALUES (?, ?)", rows
    )
    reference_count += cursor.rowcount
    if reference_count > MAX_REFERENCE_OBSERVATIONS:
        raise ValueError(
            f"Selected reference parts exceed the {MAX_REFERENCE_OBSERVATIONS:,} relationship processing limit."
        )
    return reference_count


def _transform_reference_file(
    connection: sqlite3.Connection, path: Path, *, url: str, digest: str
) -> int:
    existing = connection.execute(
        "SELECT sha256, records_received, records_quarantined FROM processed_reference_files WHERE url=?",
        (url,),
    ).fetchone()
    if existing:
        if existing[0] != digest:
            raise ValueError(f"Previously processed references file changed: {url}")
        return existing[1]
    received = quarantined = 0
    reference_count = connection.execute(
        "SELECT COUNT(*) FROM references_by_work"
    ).fetchone()[0]
    with connection:
        for _, record, error in _read_gzip_lines(path):
            received += 1
            if error or record is None:
                quarantined += 1
                continue
            source_id = _openalex_id(record.get("id"))
            targets = record.get("references") or []
            if source_id is None or not isinstance(targets, list):
                quarantined += 1
                continue
            reference_count = _insert_reference_pairs(
                connection,
                (
                    (source_id, target_id)
                    for value in targets
                    if (target_id := _openalex_id(value))
                ),
                reference_count,
            )
        connection.execute(
            "INSERT INTO processed_reference_files VALUES (?, ?, ?, ?)",
            (url, digest, received, quarantined),
        )
    return received, quarantined


def _transform_file(
    connection: sqlite3.Connection,
    path: Path,
    *,
    source_url: str,
    source_sha256: str,
    max_records: int,
    sample_seed: int | None,
    topic_ids: set[str],
    discipline_ids: set[str],
    from_year: int | None,
    to_year: int | None,
    seed_ids: set[str],
    seed_neighborhood_ids: set[str],
) -> tuple[int, int, int]:
    existing = connection.execute(
        "SELECT sha256, records_received, records_normalized, records_quarantined FROM processed_files WHERE url=?",
        (source_url,),
    ).fetchone()
    if existing:
        if existing[0] != source_sha256:
            raise ValueError(
                f"Previously processed snapshot file changed: {source_url}"
            )
        return tuple(existing[1:])
    received = normalized_count = quarantined = 0
    with connection:
        for line_number, source, error in _read_gzip_lines(path):
            received += 1
            if error or source is None:
                quarantined += 1
                continue
            try:
                work = OpenAlexWork.model_validate(source)
            except ValidationError:
                quarantined += 1
                continue
            source_id = work.id
            short_id = _openalex_id(source_id)
            if short_id is None:
                quarantined += 1
                continue
            references = {_openalex_id(value) for value in work.referenced_works}
            if not _matches(
                source,
                topic_ids=topic_ids,
                discipline_ids=discipline_ids,
                from_year=from_year,
                to_year=to_year,
            ):
                continue
            if (
                seed_ids
                and short_id not in seed_neighborhood_ids
                and not references.intersection(seed_ids)
            ):
                continue
            normalized = normalize_work(work)
            connection.executemany(
                "INSERT OR IGNORE INTO references_by_work VALUES (?, ?)",
                [
                    (short_id, target_id)
                    for value in work.referenced_works
                    if (target_id := _openalex_id(value))
                ],
            )
            sample_key = (
                _stable_sample_key(sample_seed, source_id)
                if sample_seed is not None
                else f"{received:020d}:{source_id}"
            )
            row = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
            present = connection.execute(
                "SELECT 1 FROM works WHERE source_id=?", (source_id,)
            ).fetchone()
            if present:
                continue
            count = connection.execute("SELECT COUNT(*) FROM works").fetchone()[0]
            if count < max_records:
                connection.execute(
                    "INSERT INTO works VALUES (?, ?, ?)", (source_id, sample_key, row)
                )
            elif sample_seed is not None:
                worst = connection.execute(
                    "SELECT source_id, sample_key FROM works ORDER BY sample_key DESC, source_id DESC LIMIT 1"
                ).fetchone()
                if (sample_key, source_id) < (worst[1], worst[0]):
                    connection.execute(
                        "DELETE FROM works WHERE source_id=?", (worst[0],)
                    )
                    connection.execute(
                        "INSERT INTO works VALUES (?, ?, ?)",
                        (source_id, sample_key, row),
                    )
            else:
                continue
            normalized_count += 1
        connection.execute(
            "INSERT INTO processed_files VALUES (?, ?, ?, ?, ?)",
            (source_url, source_sha256, received, normalized_count, quarantined),
        )
    return received, normalized_count, quarantined


def _scan_work_references(connection: sqlite3.Connection, path: Path) -> None:
    reference_count = connection.execute(
        "SELECT COUNT(*) FROM references_by_work"
    ).fetchone()[0]
    with connection:
        for _, record, error in _read_gzip_lines(path):
            if error or record is None:
                continue
            source_id = _openalex_id(record.get("id"))
            references = record.get("referenced_works") or []
            if source_id is None or not isinstance(references, list):
                continue
            reference_count = _insert_reference_pairs(
                connection,
                (
                    (source_id, target_id)
                    for value in references
                    if (target_id := _openalex_id(value))
                ),
                reference_count,
            )


async def ingest_openalex_snapshot(
    *,
    output: Path,
    manifest_path: Path | None = None,
    file_offset: int = 0,
    max_files: int = 1,
    reference_file_offset: int = 0,
    max_reference_files: int = 1,
    max_records: int = 100,
    topic_ids: list[str] | None = None,
    discipline_ids: list[str] | None = None,
    from_year: int | None = None,
    to_year: int | None = None,
    seed_works: list[str] | None = None,
    sample_seed: int | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    if not 1 <= max_records <= MAX_OUTPUT_RECORDS:
        raise ValueError(f"max_records must be between 1 and {MAX_OUTPUT_RECORDS}.")
    if not 1 <= max_files <= MAX_FILES or not 1 <= max_reference_files <= MAX_FILES:
        raise ValueError(f"File limits must be between 1 and {MAX_FILES}.")
    if file_offset < 0 or reference_file_offset < 0:
        raise ValueError("Snapshot file offsets must be nonnegative.")
    if from_year is not None and not 1500 <= from_year <= 3000:
        raise ValueError("from_year must be between 1500 and 3000.")
    if to_year is not None and not 1500 <= to_year <= 3000:
        raise ValueError("to_year must be between 1500 and 3000.")
    if sample_seed is not None and not 0 <= sample_seed <= 2_147_483_647:
        raise ValueError("sample_seed must be between 0 and 2147483647.")
    if from_year is not None and to_year is not None and from_year > to_year:
        raise ValueError("from_year must be earlier than or equal to to_year.")
    if len(seed_works or []) > 100:
        raise ValueError("At most 100 seed work IDs may be supplied.")
    topics = {_openalex_id(value, "T") for value in topic_ids or []}
    disciplines = {_openalex_id(value, "F") for value in discipline_ids or []}
    if None in topics or None in disciplines:
        raise ValueError(
            "Topic IDs must be OpenAlex T IDs and discipline IDs must be OpenAlex F IDs."
        )
    topics.discard(None)
    disciplines.discard(None)
    seeds = {_openalex_id(value) for value in seed_works or []}
    if None in seeds:
        raise ValueError("seed_works must contain OpenAlex work IDs.")
    seeds.discard(None)
    config = {
        "file_offset": file_offset,
        "max_files": max_files,
        "reference_file_offset": reference_file_offset,
        "max_reference_files": max_reference_files,
        "max_records": max_records,
        "topic_ids": sorted(topics),
        "discipline_ids": sorted(disciplines),
        "from_year": from_year,
        "to_year": to_year,
        "seed_works": sorted(seeds),
        "sample_seed": sample_seed,
    }
    if output.exists() and not resume:
        raise FileExistsError(
            f"Output already exists: {output}. Pass --resume or choose a new directory."
        )
    checkpoint_path = output / "checkpoint.json"
    if resume and not checkpoint_path.is_file():
        raise FileNotFoundError(
            f"Cannot resume without a snapshot checkpoint: {checkpoint_path}"
        )
    run_started = datetime.now(UTC).isoformat()
    output.mkdir(parents=True, exist_ok=True)
    if resume and checkpoint_path.is_file():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if checkpoint.get("config") != config:
            raise ValueError(
                "Snapshot selection changed; resume with the original options or choose a new output directory."
            )
    else:
        checkpoint = {
            "config": config,
            "downloaded_files": {},
            "manifest_sha256": None,
            "retrieved_at_started": run_started,
        }
    run_started = checkpoint.get("retrieved_at_started", run_started)
    async with httpx.AsyncClient(timeout=httpx.Timeout(120)) as client:
        manifest, raw_manifest, manifest_sha = await _load_manifest(
            client, manifest_path
        )
        if checkpoint.get("manifest_sha256") not in (None, manifest_sha):
            raise ValueError(
                "Snapshot manifest changed since the checkpoint was created."
            )
        selected = _selected_files(
            manifest, entity="works", offset=file_offset, limit=max_files
        )
        try:
            reference_manifest_files = _manifest_files(manifest, "references")
        except ValueError:
            selected_references = []
        else:
            selected_references = (
                _selected_files(
                    manifest,
                    entity="references",
                    offset=reference_file_offset,
                    limit=max_reference_files,
                )
                if reference_manifest_files
                else []
            )
        checkpoint["manifest_sha256"] = manifest_sha
        _atomic_json(checkpoint_path, checkpoint)
        _atomic_json(output / "snapshot-manifest.json", manifest)
        downloads = checkpoint.setdefault("downloaded_files", {})
        acquired: dict[str, list[tuple[dict[str, Any], Path, dict[str, Any]]]] = {
            "works": [],
            "references": [],
        }
        for entity, entries, offset in (
            ("works", selected, file_offset),
            ("references", selected_references, reference_file_offset),
        ):
            for index, entry in enumerate(entries, start=offset):
                url = _file_url(entry)
                filename = f"snapshot-{entity}-{index:06d}.jsonl.gz"
                path = output / filename
                cached = downloads.get(url)
                if cached and path.is_file() and _digest(path) == cached.get("sha256"):
                    file_info = cached
                else:
                    meta = entry.get("meta") or {}
                    expected_bytes = meta.get("content_length")
                    file_info = await _download_file(
                        client,
                        url,
                        path,
                        expected_bytes if isinstance(expected_bytes, int) else None,
                    )
                    downloads[url] = file_info
                    _atomic_json(checkpoint_path, checkpoint)
                acquired[entity].append((entry, path, file_info))
    state_db = output / "snapshot-state.sqlite"
    connection = _create_state_db(state_db)
    try:
        for _, path, file_info in acquired["references"]:
            _transform_reference_file(
                connection,
                path,
                url=file_info["url"],
                digest=file_info["sha256"],
            )
        for _, path, _ in acquired["works"]:
            _scan_work_references(connection, path)
        neighborhood = set(seeds)
        if seeds:
            placeholders = ",".join("?" for _ in seeds)
            neighborhood.update(
                row[0]
                for row in connection.execute(
                    f"SELECT target_id FROM references_by_work WHERE source_id IN ({placeholders})",
                    tuple(sorted(seeds)),
                )
            )
            neighborhood.update(
                row[0]
                for row in connection.execute(
                    f"SELECT DISTINCT source_id FROM references_by_work WHERE target_id IN ({placeholders})",
                    tuple(sorted(seeds)),
                )
            )
        for _, path, file_info in acquired["works"]:
            _transform_file(
                connection,
                path,
                source_url=file_info["url"],
                source_sha256=file_info["sha256"],
                max_records=max_records,
                sample_seed=sample_seed,
                topic_ids=topics,
                discipline_ids=disciplines,
                from_year=from_year,
                to_year=to_year,
                seed_ids=seeds,
                seed_neighborhood_ids=neighborhood,
            )
        cursor = connection.execute("SELECT source_id, record FROM works")
        while batch := cursor.fetchmany(500):
            with connection:
                for source_id, record_text in batch:
                    record = json.loads(record_text)
                    references = {
                        target
                        for value in record.get("referenced_source_ids") or []
                        if (target := _openalex_id(value))
                    }
                    references.update(
                        row[0]
                        for row in connection.execute(
                            "SELECT target_id FROM references_by_work WHERE source_id=?",
                            (_openalex_id(source_id),),
                        )
                    )
                    record["referenced_source_ids"] = [
                        f"https://openalex.org/{value}" for value in sorted(references)
                    ]
                    connection.execute(
                        "UPDATE works SET record=? WHERE source_id=?",
                        (
                            json.dumps(
                                record, ensure_ascii=False, separators=(",", ":")
                            ),
                            source_id,
                        ),
                    )
        normalized_path = output / "normalized-000001.jsonl"
        descriptor, temporary = tempfile.mkstemp(prefix=".normalized-", dir=output)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                cursor = connection.execute(
                    "SELECT record FROM works ORDER BY sample_key, source_id"
                )
                for (record,) in cursor:
                    stream.write(record + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, normalized_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    finally:
        connection.close()
    source_files = {
        entity: [
            {
                **file_info,
                "manifest_record_count": (entry.get("meta") or {}).get("record_count"),
                "partition": urlparse(file_info["url"]).path.rsplit("/", 2)[-2],
            }
            for entry, _, file_info in files
        ]
        for entity, files in acquired.items()
    }
    connection_count = sqlite3.connect(state_db)
    try:
        total_records = connection_count.execute(
            "SELECT COUNT(*) FROM works"
        ).fetchone()[0]
        processing = connection_count.execute(
            "SELECT COALESCE(SUM(records_received),0), COALESCE(SUM(records_quarantined),0) FROM processed_files"
        ).fetchone()
        references_observed = connection_count.execute(
            "SELECT COUNT(*) FROM references_by_work"
        ).fetchone()[0]
        references_matched = connection_count.execute(
            "SELECT COUNT(*) FROM references_by_work r JOIN works w ON w.source_id='https://openalex.org/' || r.source_id"
        ).fetchone()[0]
        reference_files_processed = connection_count.execute(
            "SELECT COUNT(*) FROM processed_reference_files"
        ).fetchone()[0]
        reference_processing = connection_count.execute(
            "SELECT COALESCE(SUM(records_received),0), COALESCE(SUM(records_quarantined),0) FROM processed_reference_files"
        ).fetchone()
    finally:
        connection_count.close()
    report = {
        "source": "OpenAlex Works Snapshot JSONL",
        "dataset_release_id": f"openalex-snapshot-{_release_date(manifest) or 'unknown'}-{uuid4().hex[:8]}",
        "source_release": _release_date(manifest),
        "snapshot_release_date": _release_date(manifest),
        "snapshot_format": "jsonl",
        "snapshot_entities": ["works", "references"],
        "retrieved_at_started": run_started,
        "snapshot_manifest_sha256": manifest_sha,
        "snapshot_manifest_bytes": len(raw_manifest),
        "selection": config,
        "source_files": source_files,
        "records_received": processing[0],
        "records_normalized": total_records,
        "records_quarantined": processing[1],
        "references_observed": references_observed,
        "references_matched_to_selected_works": references_matched,
        "reference_files_processed": reference_files_processed,
        "reference_records_received": reference_processing[0],
        "reference_records_quarantined": reference_processing[1],
        "normalized_pages": [
            {
                "path": normalized_path.name,
                "sha256": _digest(normalized_path),
                "bytes": normalized_path.stat().st_size,
            }
        ],
        "parquet_pages": [],
        "data_license": "OpenAlex database data is released under CC0 1.0 Universal. Snapshot license and release notes: https://openalex.s3.amazonaws.com/LICENSE.txt and https://openalex.s3.amazonaws.com/RELEASE_NOTES.txt.",
        "complete": True,
        "provenance_note": "Only the listed snapshot part files were acquired and inspected. Filters and sample configuration describe the selected scope; absence from this release does not imply absence from OpenAlex.",
    }
    report["retrieved_at_completed"] = datetime.now(UTC).isoformat()
    _atomic_json(output / "manifest.json", report)
    for suffix in ("", "-wal", "-shm"):
        Path(f"{state_db}{suffix}").unlink(missing_ok=True)
    return report
