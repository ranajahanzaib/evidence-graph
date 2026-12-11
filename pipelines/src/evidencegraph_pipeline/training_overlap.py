from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MAX_TRAINING_WORKS = 1_000_000
MAX_INVENTORY_BYTES = 100_000_000
OVERLAP_SAMPLE_SIZE = 100


def _required_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string.")
    return value.strip()


def _timestamp(value: Any, field: str) -> str:
    text = _required_text(value, field)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO 8601 timestamp.") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone.")
    return parsed.astimezone(UTC).isoformat()


def _sample_add(sample: set[str], identifier: str) -> None:
    """Keep the lexicographically smallest bounded set, independent of input order."""
    if identifier in sample:
        return
    if len(sample) < OVERLAP_SAMPLE_SIZE:
        sample.add(identifier)
        return
    largest = max(sample)
    if identifier < largest:
        sample.remove(largest)
        sample.add(identifier)


def _overlap_result(
    *,
    status: str,
    identifier_count: int,
    overlap_count: int | None,
    sample: set[str] | None,
    missing_identifier_count: int = 0,
) -> dict[str, Any]:
    return {
        "status": status,
        "identifier_count": identifier_count,
        "missing_identifier_count": missing_identifier_count,
        "overlap_count": overlap_count,
        "overlap_sample": sorted(sample) if sample is not None else [],
        "sample_limit": OVERLAP_SAMPLE_SIZE,
    }


def assess_training_overlap(
    training_file: Path | None,
    query_work_ids: list[str],
    rankings: dict[str, list[str]],
) -> dict[str, Any]:
    """Compare exact canonical work IDs with an optional caller-supplied inventory."""
    if training_file is None:
        return {
            "status": "not_assessed",
            "training_inventory": None,
            "training_inventory_sha256": None,
            "training_work_count": None,
            "query_work_overlap": _overlap_result(
                status="not_assessed",
                identifier_count=0,
                overlap_count=None,
                sample=None,
                missing_identifier_count=len(rankings),
            ),
            "returned_work_overlap": _overlap_result(
                status="not_assessed",
                identifier_count=sum(len(ids) for ids in rankings.values()),
                overlap_count=None,
                sample=None,
            ),
        }

    inventory_path = Path(training_file)
    try:
        raw = inventory_path.read_bytes()
    except OSError as error:
        raise ValueError(
            f"Could not read training inventory {inventory_path}: {error}"
        ) from error
    if len(raw) > MAX_INVENTORY_BYTES:
        raise ValueError(f"Training inventory exceeds {MAX_INVENTORY_BYTES} bytes.")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeDecodeError as error:
        raise ValueError(
            f"Training inventory {inventory_path} must be UTF-8 JSONL."
        ) from error
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(
                f"{inventory_path}:{line_number} is not valid JSON."
            ) from error
        if not isinstance(row, dict):
            raise TypeError(f"{inventory_path}:{line_number} must be a JSON object.")
        rows.append(row)
    if not rows or rows[0].get("record_type") != "manifest":
        raise ValueError("The training inventory must begin with a manifest record.")
    manifest = rows[0]
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported training inventory schema_version; expected {SCHEMA_VERSION}."
        )
    source_release_ids = manifest.get("source_release_ids", [])
    if not isinstance(source_release_ids, list) or any(
        not isinstance(item, str) or not item.strip() for item in source_release_ids
    ):
        raise ValueError("source_release_ids must be a list of non-empty strings.")
    normalized_manifest = {
        "schema_version": SCHEMA_VERSION,
        "training_set_id": _required_text(
            manifest.get("training_set_id"), "training_set_id"
        ),
        "source": _required_text(manifest.get("source"), "source"),
        "source_release_ids": source_release_ids,
        "recorded_at": _timestamp(manifest.get("recorded_at"), "recorded_at"),
        "inventory_method": _required_text(
            manifest.get("inventory_method"), "inventory_method"
        ),
        "license_note": _required_text(manifest.get("license_note"), "license_note"),
    }
    training_work_ids: set[str] = set()
    for line_number, row in enumerate(rows[1:], start=2):
        if row.get("record_type") != "work":
            raise ValueError(
                f"Training inventory record {line_number} must have record_type 'work'."
            )
        work_id = _required_text(
            row.get("work_id"), f"training inventory record {line_number} work_id"
        )
        if work_id in training_work_ids:
            raise ValueError(f"Training inventory repeats work ID {work_id}.")
        training_work_ids.add(work_id)
        if len(training_work_ids) > MAX_TRAINING_WORKS:
            raise ValueError(
                f"Training inventory exceeds {MAX_TRAINING_WORKS} work IDs."
            )

    query_sample: set[str] = set()
    query_overlap_count = 0
    for work_id in query_work_ids:
        if work_id in training_work_ids:
            query_overlap_count += 1
            _sample_add(query_sample, work_id)

    returned_work_count = 0
    returned_overlap_count = 0
    returned_sample: set[str] = set()
    for work_ids in rankings.values():
        for work_id in work_ids:
            returned_work_count += 1
            if work_id in training_work_ids:
                returned_overlap_count += 1
                _sample_add(returned_sample, work_id)

    query_missing_count = max(0, len(rankings) - len(query_work_ids))
    query_result = _overlap_result(
        status="assessed" if query_work_ids else "not_assessed",
        identifier_count=len(query_work_ids),
        overlap_count=query_overlap_count if query_work_ids else None,
        sample=query_sample if query_work_ids else None,
        missing_identifier_count=query_missing_count,
    )
    return {
        "status": "assessed",
        "training_inventory": normalized_manifest,
        "training_inventory_sha256": hashlib.sha256(raw).hexdigest(),
        "training_work_count": len(training_work_ids),
        "query_work_overlap": query_result,
        "returned_work_overlap": _overlap_result(
            status="assessed",
            identifier_count=returned_work_count,
            overlap_count=returned_overlap_count,
            sample=returned_sample,
        ),
        "limitations": [
            "Exact canonical work-ID comparison cannot detect version, title, text, or unlisted training-data overlap.",
            "Overlap counts for returned works count result occurrences; the sample contains unique work IDs.",
        ],
    }
