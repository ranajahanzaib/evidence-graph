from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO
from uuid import uuid4

import httpx
import zstandard

DATASET_ID = "allenai/peS2o"
API_ROOT = "https://huggingface.co/api/datasets"
FILE_ROOT = "https://huggingface.co/datasets"
MAX_RECORD_BYTES = 128 * 1024 * 1024
SHARD_PATTERN = re.compile(r"data/v3/train-(\d{4})-of-(\d{4})\.zst$")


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


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_pes2o_record(
    record: dict[str, Any],
    *,
    record_index: int,
    retrieved_at: str | None = None,
    source_revision: str | None = None,
) -> dict[str, Any]:
    """Normalize observed V3 fields while retaining source and license uncertainty."""
    metadata = record.get("metadata")
    if not isinstance(metadata, dict):
        raise TypeError("metadata must be a JSON object")
    record_id = record.get("id")
    source = record.get("source")
    version = record.get("version")
    text = record.get("text")
    title = metadata.get("title")
    if not isinstance(record_id, str) or not record_id.strip():
        raise ValueError("id must be a non-empty Semantic Scholar Corpus ID")
    if source not in {"pes2o/s2ag", "pes2o/s2orc"}:
        raise ValueError("source must be pes2o/s2ag or pes2o/s2orc")
    if not isinstance(version, str) or not version.startswith("v3"):
        raise ValueError("version must identify a peS2o V3 variant")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("metadata.title must be a non-empty string")
    for field in ("added", "created"):
        if not isinstance(record.get(field), str) or not record[field].strip():
            raise ValueError(f"{field} must be a non-empty source date string")
    if metadata.get("abstract") is not None and not isinstance(
        metadata.get("abstract"), str
    ):
        raise ValueError("metadata.abstract, when present, must be a string")

    document_license = record.get("license")
    if document_license is None:
        document_license = metadata.get("license")
    if document_license is not None and not isinstance(document_license, str):
        raise ValueError("document license, when present, must be a string")
    if isinstance(document_license, str):
        document_license = document_license.strip() or None
    return {
        "source": "peS2o",
        "source_id": record_id,
        "source_record_index": record_index,
        "source_collection": source,
        "source_version": version,
        "source_revision": source_revision,
        "source_retrieved_at": retrieved_at,
        "text_kind": "title_abstract" if source == "pes2o/s2ag" else "full_text",
        "added": record["added"],
        "created": record["created"],
        "title": title.strip(),
        "abstract": metadata.get("abstract"),
        "text": text,
        "metadata": metadata,
        "document_license": document_license,
        "document_license_status": "provided"
        if document_license
        else "not_provided_by_record",
    }


def _resolve_revision_and_shards(
    client: httpx.Client, revision: str | None
) -> tuple[str, list[dict[str, Any]]]:
    resolved_revision = revision
    if resolved_revision is None:
        response = client.get(f"{API_ROOT}/{DATASET_ID}")
        response.raise_for_status()
        resolved_revision = response.json().get("sha")
    if not isinstance(resolved_revision, str) or not re.fullmatch(
        r"[0-9a-f]{40}", resolved_revision
    ):
        raise ValueError(
            "The dataset repository did not provide a valid immutable revision SHA."
        )
    response = client.get(
        f"{API_ROOT}/{DATASET_ID}/tree/{resolved_revision}/data/v3",
        params={"recursive": "true"},
    )
    response.raise_for_status()
    entries = response.json()
    if not isinstance(entries, list):
        raise TypeError("The dataset file listing was not a JSON array.")
    shards = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            continue
        match = SHARD_PATTERN.fullmatch(entry["path"])
        if not match:
            continue
        lfs = entry.get("lfs") or {}
        sha256 = lfs.get("oid") if isinstance(lfs, dict) else None
        if not isinstance(sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", sha256):
            continue
        shards.append(
            {
                "index": int(match.group(1)),
                "count": int(match.group(2)),
                "path": entry["path"],
                "bytes": entry.get("size"),
                "sha256": sha256,
            }
        )
    shards.sort(key=lambda shard: shard["index"])
    if not shards or any(shard["count"] != len(shards) for shard in shards):
        raise ValueError(
            "No complete, checksummed peS2o V3 train shard listing was found."
        )
    return resolved_revision, shards


def _download_shard(
    client: httpx.Client, *, revision: str, shard: dict[str, Any], output: Path
) -> Path:
    destination = output / Path(shard["path"]).name
    partial = destination.with_suffix(destination.suffix + ".part")
    expected_size = shard.get("bytes")
    if destination.exists():
        if (
            destination.stat().st_size == expected_size
            and _sha256(destination) == shard["sha256"]
        ):
            return destination
        raise FileExistsError(
            f"Existing shard {destination} does not match the pinned source checksum. "
            "Choose a new output directory or remove that file explicitly."
        )

    url = f"{FILE_ROOT}/{DATASET_ID}/resolve/{revision}/{shard['path']}"
    for attempt in range(5):
        offset = partial.stat().st_size if partial.exists() else 0
        if expected_size is not None and offset >= expected_size:
            partial.unlink(missing_ok=True)
            offset = 0
        headers = {"Accept-Encoding": "identity"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            with client.stream("GET", url, headers=headers) as response:
                if offset and response.status_code == 200:
                    offset = 0
                    partial.unlink(missing_ok=True)
                elif offset and response.status_code != 206:
                    raise ValueError("The source did not honor the shard resume range.")
                response.raise_for_status()
                if offset:
                    content_range = response.headers.get("Content-Range", "")
                    if not content_range.startswith(f"bytes {offset}-"):
                        raise ValueError(
                            "The resumed shard response starts at an unexpected byte."
                        )
                mode = "ab" if offset else "wb"
                with partial.open(mode) as target:
                    for chunk in response.iter_bytes(1024 * 1024):
                        target.write(chunk)
        except (httpx.HTTPError, OSError):
            if attempt == 4:
                raise
            continue
        if expected_size is not None and partial.stat().st_size != expected_size:
            if attempt == 4:
                raise ValueError(
                    "Downloaded shard size does not match the repository listing."
                )
            continue
        if _sha256(partial) != shard["sha256"]:
            partial.unlink(missing_ok=True)
            raise ValueError(
                "Downloaded shard SHA-256 does not match the repository listing."
            )
        os.replace(partial, destination)
        return destination
    raise RuntimeError("Could not download the peS2o shard after retries.")


def _bounded_lines(source: BinaryIO):
    line_number = 0
    while True:
        line = source.readline(MAX_RECORD_BYTES + 1)
        if not line:
            return
        line_number += 1
        if len(line) > MAX_RECORD_BYTES:
            if not line.endswith(b"\n"):
                while True:
                    rest = source.readline(1024 * 1024)
                    if not rest or rest.endswith(b"\n"):
                        break
            yield (
                line_number,
                None,
                "record exceeds the 128 MiB per-record processing limit",
            )
            continue
        try:
            yield line_number, json.loads(line), None
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            yield line_number, None, f"invalid JSON record: {error}"


def _normalize_shard(
    shard_path: Path,
    *,
    output: Path,
    start_record: int,
    max_records: int,
    retrieved_at: str | None = None,
    source_revision: str | None = None,
) -> tuple[int, int, int, int]:
    normalized_path = output / "normalized.jsonl"
    quarantine_path = output / "quarantine.jsonl"
    normalized_tmp = normalized_path.with_suffix(".jsonl.tmp")
    quarantine_tmp = quarantine_path.with_suffix(".jsonl.tmp")
    received = normalized = quarantined = skipped = 0
    decompressor = zstandard.ZstdDecompressor()
    try:
        with (
            shard_path.open("rb") as compressed,
            decompressor.stream_reader(compressed) as reader,
            io.BufferedReader(reader) as buffered,
            normalized_tmp.open("w", encoding="utf-8") as normalized_file,
            quarantine_tmp.open("w", encoding="utf-8") as quarantine_file,
        ):
            for source_index, record, parse_error in _bounded_lines(buffered):
                if not record and not parse_error:
                    continue
                if source_index <= start_record:
                    skipped += 1
                    continue
                if received >= max_records:
                    break
                received += 1
                if parse_error:
                    quarantine = {"record_index": source_index, "reason": parse_error}
                    quarantined += 1
                elif not isinstance(record, dict):
                    quarantine = {
                        "record_index": source_index,
                        "reason": "record is not a JSON object",
                    }
                    quarantined += 1
                else:
                    try:
                        normalized_record = normalize_pes2o_record(
                            record,
                            record_index=source_index,
                            retrieved_at=retrieved_at,
                            source_revision=source_revision,
                        )
                    except (TypeError, ValueError) as error:
                        quarantine = {
                            "record_index": source_index,
                            "source_id": record.get("id"),
                            "reason": str(error),
                        }
                        quarantined += 1
                    else:
                        normalized_file.write(
                            json.dumps(
                                normalized_record,
                                ensure_ascii=False,
                                separators=(",", ":"),
                            )
                            + "\n"
                        )
                        normalized += 1
                        continue
                quarantine_file.write(
                    json.dumps(quarantine, ensure_ascii=False, separators=(",", ":"))
                    + "\n"
                )
        os.replace(normalized_tmp, normalized_path)
        os.replace(quarantine_tmp, quarantine_path)
    finally:
        normalized_tmp.unlink(missing_ok=True)
        quarantine_tmp.unlink(missing_ok=True)
    return received, normalized, quarantined, skipped


def ingest_pes2o_v3(
    *,
    output: Path,
    max_records: int,
    shard_index: int = 0,
    start_record: int = 0,
    revision: str | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    if max_records < 1 or max_records > 1_000_000:
        raise ValueError("max_records must be between 1 and 1,000,000.")
    if shard_index < 0 or start_record < 0:
        raise ValueError("shard_index and start_record must not be negative.")
    output.mkdir(parents=True, exist_ok=True)
    manifest_path = output / "manifest.json"
    checkpoint_path = output / "checkpoint.json"
    if manifest_path.exists():
        raise FileExistsError(
            f"{manifest_path} already exists; choose a new output directory."
        )
    if checkpoint_path.exists() and not resume:
        raise FileExistsError(
            f"{checkpoint_path} exists; pass --resume or choose a new output directory."
        )
    if resume and checkpoint_path.exists():
        checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if (
            checkpoint.get("max_records"),
            checkpoint.get("shard_index"),
            checkpoint.get("start_record"),
        ) != (max_records, shard_index, start_record):
            raise ValueError(
                "Resume settings differ from the saved shard and selection."
            )
        saved_revision = checkpoint.get("revision")
        if revision is not None and revision != saved_revision:
            raise ValueError(
                "The requested revision differs from the saved download checkpoint."
            )
        revision = saved_revision
        started_at = checkpoint.get("retrieved_at_started")
    else:
        if resume:
            raise FileNotFoundError(
                f"No resumable checkpoint found at {checkpoint_path}."
            )
        if any(output.glob("*.zst.part")):
            raise FileExistsError(
                "A partial shard exists; rerun with --resume or choose a new output directory."
            )
        started_at = datetime.now(UTC).isoformat()

    with httpx.Client(
        timeout=httpx.Timeout(60),
        headers={"User-Agent": "EvidenceGraph peS2o V3 acquisition"},
    ) as client:
        revision, shards = _resolve_revision_and_shards(client, revision)
        if shard_index >= len(shards):
            raise ValueError(f"shard_index must be between 0 and {len(shards) - 1}.")
        shard = shards[shard_index]
        checkpoint = {
            "revision": revision,
            "shard_index": shard_index,
            "start_record": start_record,
            "max_records": max_records,
            "retrieved_at_started": started_at,
        }
        _atomic_json(checkpoint_path, checkpoint)
        raw_path = _download_shard(
            client, revision=revision, shard=shard, output=output
        )

    records_received, records_normalized, records_quarantined, records_skipped = (
        _normalize_shard(
            raw_path,
            output=output,
            start_record=start_record,
            max_records=max_records,
            retrieved_at=started_at,
            source_revision=revision,
        )
    )
    manifest = {
        "source": "peS2o V3",
        "dataset_id": DATASET_ID,
        "source_revision": revision,
        "source_release": "peS2o V3 at the recorded immutable repository revision",
        "dataset_license_note": "The dataset repository card declares ODC-BY. V3 records may not contain an individual document license; such values are kept null and labeled not provided by the record.",
        "dataset_release_id": f"pes2o-v3-{revision[:12]}-shard-{shard_index:04d}-{uuid4().hex[:8]}",
        "shard": shard,
        "selection": {
            "strategy": "source-order prefix within one selected immutable shard",
            "start_record": start_record,
            "max_records": max_records,
            "records_skipped": records_skipped,
        },
        "retrieved_at_started": started_at,
        "retrieved_at_completed": datetime.now(UTC).isoformat(),
        "records_received": records_received,
        "records_normalized": records_normalized,
        "records_quarantined": records_quarantined,
        "raw_shard": {
            "path": raw_path.name,
            "bytes": raw_path.stat().st_size,
            "sha256": _sha256(raw_path),
        },
        "normalized_artifact": {
            "path": "normalized.jsonl",
            "bytes": (output / "normalized.jsonl").stat().st_size,
            "sha256": _sha256(output / "normalized.jsonl"),
        },
        "quarantine_artifact": {
            "path": "quarantine.jsonl",
            "bytes": (output / "quarantine.jsonl").stat().st_size,
            "sha256": _sha256(output / "quarantine.jsonl"),
        },
        "complete": True,
        "provenance_note": "The selected peS2o records contain text, not complete references. This adapter does not create citations or infer relationships from text.",
    }
    _atomic_json(manifest_path, manifest)
    checkpoint_path.unlink(missing_ok=True)
    return manifest
