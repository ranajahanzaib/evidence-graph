from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVALUATOR_VERSION = "1.0.0"
LABEL_SCHEMA_VERSION = 1
REPORT_SCHEMA_VERSION = 1
_ARTIFACTS = (
    "identity-links.jsonl",
    "identity-candidates.jsonl",
    "unresolved-records.jsonl",
    "identity-groups.jsonl",
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise ValueError(f"Could not read {path}: {error}") from error
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}:{line_number} is not valid JSON.") from error
        if not isinstance(value, dict):
            raise TypeError(f"{path}:{line_number} must be a JSON object.")
        rows.append(value)
    return rows


def _require_text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string.")
    return value.strip()


def _require_timestamp(value: Any, field: str) -> str:
    text = _require_text(value, field)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO 8601 timestamp.") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone.")
    return parsed.astimezone(UTC).isoformat()


def _load_labels(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise ValueError(f"Could not read label file {path}: {error}") from error
    rows = _read_jsonl(path)
    if not rows:
        raise ValueError("The label file must start with a dataset manifest.")
    manifest, labels = rows[0], rows[1:]
    if manifest.get("record_type") != "manifest":
        raise ValueError("The first JSONL record must have record_type 'manifest'.")
    if manifest.get("schema_version") != LABEL_SCHEMA_VERSION:
        raise ValueError(f"Unsupported label schema_version; expected {LABEL_SCHEMA_VERSION}.")
    source_release_ids = manifest.get("source_release_ids")
    if (
        not isinstance(source_release_ids, list)
        or not source_release_ids
        or any(not isinstance(item, str) or not item.strip() for item in source_release_ids)
    ):
        raise ValueError("source_release_ids must contain one or more non-empty release IDs.")
    normalized_manifest = {
        "schema_version": LABEL_SCHEMA_VERSION,
        "dataset_id": _require_text(manifest.get("dataset_id"), "dataset_id"),
        "source_release_ids": sorted(set(source_release_ids)),
        "retrieved_at": _require_timestamp(manifest.get("retrieved_at"), "retrieved_at"),
        "license": _require_text(manifest.get("license"), "license"),
        "review_method": _require_text(manifest.get("review_method"), "review_method"),
    }
    normalized_labels: list[dict[str, Any]] = []
    seen: dict[tuple[str, str], bool] = {}
    for index, label in enumerate(labels, start=2):
        if label.get("record_type") != "pair_label":
            raise ValueError(f"Label record {index} must have record_type 'pair_label'.")
        left = _require_text(label.get("left_record_ref"), f"label {index} left_record_ref")
        right = _require_text(label.get("right_record_ref"), f"label {index} right_record_ref")
        if left == right:
            raise ValueError(f"Label record {index} cannot compare a record with itself.")
        same_work = label.get("same_work")
        if not isinstance(same_work, bool):
            raise TypeError(f"Label record {index} same_work must be a boolean.")
        pair = tuple(sorted((left, right)))
        if pair in seen:
            kind = "conflicting" if seen[pair] != same_work else "duplicate"
            raise ValueError(f"Label record {index} is a {kind} pair label for {pair}.")
        seen[pair] = same_work
        normalized_labels.append(
            {
                "left_record_ref": pair[0],
                "right_record_ref": pair[1],
                "same_work": same_work,
                "reviewer": _require_text(label.get("reviewer"), f"label {index} reviewer"),
                "reviewed_at": _require_timestamp(label.get("reviewed_at"), f"label {index} reviewed_at"),
                "evidence": _require_text(label.get("evidence"), f"label {index} evidence"),
            }
        )
    if not normalized_labels:
        raise ValueError("At least one reviewed pair label is required.")
    return normalized_manifest, normalized_labels, _sha256(raw)


def _load_resolution(
    path: Path,
) -> tuple[dict[str, str], set[str], set[str], set[str], str, set[str]]:
    try:
        raw_manifest = (path / "manifest.json").read_bytes()
        manifest = json.loads(raw_manifest)
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read identity-resolution manifest in {path}.") from error
    if not isinstance(manifest, dict) or manifest.get("complete") is not True:
        raise ValueError("The identity-resolution artifact must have a complete manifest.")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise TypeError("The identity-resolution manifest has no artifact digests.")
    rows: dict[str, list[dict[str, Any]]] = {}
    for name in _ARTIFACTS:
        artifact = artifacts.get(name)
        artifact_path = path / name
        try:
            content = artifact_path.read_bytes()
        except OSError as error:
            raise ValueError(f"Required resolver artifact {name} is missing.") from error
        if (
            not isinstance(artifact, dict)
            or artifact.get("sha256") != _sha256(content)
            or artifact.get("bytes") != len(content)
        ):
            raise ValueError(f"Resolver artifact {name} does not match its manifest digest.")
        rows[name] = _read_jsonl(artifact_path)
    groups: dict[str, str] = {}
    known_refs: set[str] = set()
    for row in rows["identity-groups.jsonl"]:
        group_id = _require_text(row.get("identity_group"), "identity group ID")
        members = row.get("members")
        if not isinstance(members, list) or len(members) < 2:
            raise ValueError("Each identity group must contain at least two record references.")
        for member in members:
            ref = _require_text(member, "identity group record reference")
            if ref in groups:
                raise ValueError(f"Resolver artifact assigns {ref!r} to multiple groups.")
            groups[ref] = group_id
            known_refs.add(ref)
    for name in ("identity-links.jsonl", "identity-candidates.jsonl"):
        for row in rows[name]:
            for field in ("left", "right"):
                known_refs.add(_require_text(row.get(field), f"{name} {field}"))
    unresolved_refs: set[str] = set()
    for row in rows["unresolved-records.jsonl"]:
        ref = _require_text(row.get("record_ref"), "unresolved record reference")
        unresolved_refs.add(ref)
        known_refs.add(ref)
    if groups.keys() & unresolved_refs:
        raise ValueError("Resolver artifact marks a grouped record as unresolved.")
    candidate_refs = {
        ref
        for row in rows["identity-candidates.jsonl"]
        for ref in (row.get("left"), row.get("right"))
        if isinstance(ref, str)
    }
    inputs = manifest.get("inputs")
    if not isinstance(inputs, list) or not inputs or any(
        not isinstance(item, dict)
        or not isinstance(item.get("dataset_release_id"), str)
        or not item["dataset_release_id"].strip()
        for item in inputs
    ):
        raise ValueError(
            "The identity-resolution manifest must list each source dataset release ID."
        )
    source_releases = {
        item["dataset_release_id"]
        for item in inputs
    }
    return (
        groups,
        known_refs,
        unresolved_refs,
        candidate_refs,
        _sha256(raw_manifest),
        source_releases,
    )


def _metric(numerator: int, denominator: int) -> dict[str, Any]:
    return {
        "value": numerator / denominator if denominator else None,
        "numerator": numerator,
        "denominator": denominator,
    }


def evaluate_identity_resolution(
    resolution_dir: Path, label_file: Path, output_file: Path
) -> dict[str, Any]:
    """Evaluate pairwise identity links against caller-reviewed labels."""
    resolution_dir = Path(resolution_dir)
    label_file = Path(label_file)
    output_file = Path(output_file)
    if output_file.exists():
        raise FileExistsError(f"Evaluation output already exists: {output_file}.")
    labels_manifest, labels, labels_sha256 = _load_labels(label_file)
    (
        groups,
        known_refs,
        resolver_unresolved,
        candidate_refs,
        resolver_sha256,
        resolver_releases,
    ) = _load_resolution(resolution_dir)
    unknown_releases = set(labels_manifest["source_release_ids"]) - resolver_releases
    if unknown_releases:
        raise ValueError(
            "Label source_release_ids are not present in the resolver inputs: "
            + ", ".join(sorted(unknown_releases)[:5])
            + "."
        )
    unknown = sorted(
        {label[key] for label in labels for key in ("left_record_ref", "right_record_ref")}
        - known_refs
    )
    if unknown:
        raise ValueError(f"Labels refer to unknown resolver records: {', '.join(unknown[:5])}.")

    tp = fp = fn = tn = 0
    for label in labels:
        left, right = label["left_record_ref"], label["right_record_ref"]
        predicted_same = left in groups and groups.get(left) == groups.get(right)
        if label["same_work"] and predicted_same:
            tp += 1
        elif not label["same_work"] and predicted_same:
            fp += 1
        elif label["same_work"]:
            fn += 1
        else:
            tn += 1

    pair_count = len(labels)
    labeled_refs = {label[key] for label in labels for key in ("left_record_ref", "right_record_ref")}
    unresolved_count = len(labeled_refs - groups.keys())
    candidate_record_count = len(labeled_refs & candidate_refs)
    metrics = {
        "pair_count": pair_count,
        "confusion_matrix": {"true_positive": tp, "false_positive": fp, "false_negative": fn, "true_negative": tn},
        "precision": _metric(tp, tp + fp),
        "recall": _metric(tp, tp + fn),
        "f1": _metric(2 * tp, 2 * tp + fp + fn),
        "unresolved_record_count": unresolved_count,
        "labeled_record_count": len(labeled_refs),
        "unresolved_rate": _metric(unresolved_count, len(labeled_refs)),
        "candidate_record_count": candidate_record_count,
        "explicitly_unresolved_record_count": len(labeled_refs & resolver_unresolved),
    }
    evaluation_id = _sha256(
        json.dumps(
            {"labelsSha256": labels_sha256, "resolverManifestSha256": resolver_sha256, "evaluatorVersion": EVALUATOR_VERSION},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    report = {
        "schema_version": REPORT_SCHEMA_VERSION,
        "evaluation_id": evaluation_id,
        "evaluated_at": datetime.now(UTC).isoformat(),
        "evaluator_version": EVALUATOR_VERSION,
        "dataset": labels_manifest,
        "label_file_sha256": labels_sha256,
        "resolver_manifest_sha256": resolver_sha256,
        "configuration": {
            "pair_prediction": "same resolved identity group",
            "unresolved_rate_denominator": "unique record references in reviewed pairs",
            "evaluator_version": EVALUATOR_VERSION,
        },
        "metrics": metrics,
        "limitations": [
            "Metrics describe only the supplied reviewed pairs and labeled records; they are not corpus-wide estimates.",
            "A pair is predicted as the same work only when both records belong to the same resolved identity group. All other labeled pairs are treated as not resolved as the same work.",
            "Unresolved rate counts labeled record references absent from resolved identity groups; candidate records are included in that count and reported separately.",
        ],
    }
    output_file.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=f".{output_file.name}.", suffix=".tmp", dir=output_file.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")
        if output_file.exists():
            raise FileExistsError(f"Evaluation output already exists: {output_file}.")
        os.link(temporary_name, output_file)
    finally:
        Path(temporary_name).unlink(missing_ok=True)
    return report
