from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVALUATOR_VERSION = "1.0.0"
SCHEMA_VERSION = 1
MAX_CANDIDATES = 100_000
MAX_FILE_BYTES = 100_000_000
GRAPH_DISTANCE_STATUSES = {
    "distance",
    "no_path_within_limit",
    "no_path_in_indexed_graph",
    "not_assessed",
    "insufficient_coverage",
}
DUPLICATE_LABELS = {"duplicate", "version", "not_duplicate", "unknown"}
TOPICAL_LABELS = {"related", "partially_related", "unrelated", "unknown"}
COVERAGE_STATUSES = {"sufficient", "insufficient", "unknown"}


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string.")
    return value.strip()


def _timestamp(value: Any, field: str) -> str:
    text = _text(value, field)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO 8601 timestamp.") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone.")
    return parsed.astimezone(UTC).isoformat()


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _read_candidates(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"Candidate file exceeds the {MAX_FILE_BYTES}-byte limit.")
        lines = raw.decode("utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(
            f"Could not read UTF-8 candidate JSONL {path}: {error}"
        ) from error
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}:{number} is not valid JSON.") from error
        if not isinstance(row, dict):
            raise TypeError(f"{path}:{number} must be a JSON object.")
        rows.append(row)
    if not rows or rows[0].get("record_type") != "manifest":
        raise ValueError("The first JSONL record must have record_type 'manifest'.")
    manifest, records = rows[0], rows[1:]
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Unsupported schema_version; expected {SCHEMA_VERSION}.")
    releases = manifest.get("source_release_ids")
    if not isinstance(releases, list) or not releases:
        raise ValueError("source_release_ids must contain one or more release IDs.")
    releases = sorted({_text(value, "source_release_ids item") for value in releases})
    normalized_manifest = {
        "schema_version": SCHEMA_VERSION,
        "candidate_set_id": _text(manifest.get("candidate_set_id"), "candidate_set_id"),
        "source_release_ids": releases,
        "retrieval_method": _text(manifest.get("retrieval_method"), "retrieval_method"),
        "retrieved_at": _timestamp(manifest.get("retrieved_at"), "retrieved_at"),
        "review_method": _text(manifest.get("review_method"), "review_method"),
        "license_note": _text(manifest.get("license_note"), "license_note"),
    }
    candidates: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    for line_number, row in enumerate(records, start=2):
        if row.get("record_type") != "candidate":
            raise ValueError(
                f"Candidate record {line_number} must have record_type 'candidate'."
            )
        candidate_id = _text(
            row.get("candidate_id"), f"candidate {line_number} candidate_id"
        )
        if candidate_id in seen_ids:
            raise ValueError(f"Duplicate candidate_id: {candidate_id}.")
        seen_ids.add(candidate_id)
        left = _text(row.get("left_work_id"), f"candidate {line_number} left_work_id")
        right = _text(
            row.get("right_work_id"), f"candidate {line_number} right_work_id"
        )
        if left == right:
            raise ValueError(
                f"Candidate {candidate_id} cannot compare a work with itself."
            )
        pair = tuple(sorted((left, right)))
        if pair in seen_pairs:
            raise ValueError(f"Duplicate candidate work pair: {pair[0]}, {pair[1]}.")
        seen_pairs.add(pair)
        source_ids = row.get("source_ids")
        if not isinstance(source_ids, list) or not source_ids:
            raise ValueError(
                f"Candidate {candidate_id} source_ids must contain source record IDs."
            )
        normalized_sources = sorted(
            {
                _text(value, f"candidate {candidate_id} source ID")
                for value in source_ids
            }
        )
        semantic_method = _text(
            row.get("semantic_method"), f"candidate {candidate_id} semantic_method"
        )
        semantic_score = row.get("semantic_score")
        if semantic_score is not None:
            try:
                valid_score = (
                    not isinstance(semantic_score, bool)
                    and isinstance(semantic_score, (int, float))
                    and math.isfinite(float(semantic_score))
                )
            except OverflowError:
                valid_score = False
            if not valid_score:
                raise ValueError(
                    f"Candidate {candidate_id} semantic_score must be a finite number or null when unavailable."
                )
        graph_status = row.get("graph_distance_status")
        if (
            not isinstance(graph_status, str)
            or graph_status not in GRAPH_DISTANCE_STATUSES
        ):
            raise ValueError(
                f"Candidate {candidate_id} has an unsupported graph_distance_status."
            )
        path_length = row.get("citation_path_length")
        if graph_status == "distance":
            if (
                isinstance(path_length, bool)
                or not isinstance(path_length, int)
                or path_length < 1
            ):
                raise ValueError(
                    f"Candidate {candidate_id} with graph distance requires citation_path_length >= 1."
                )
        elif path_length is not None:
            raise ValueError(
                f"Candidate {candidate_id} may only set citation_path_length when graph distance is known."
            )
        coverage = row.get("coverage_status")
        if not isinstance(coverage, str) or coverage not in COVERAGE_STATUSES:
            raise ValueError(
                f"Candidate {candidate_id} has an unsupported coverage_status."
            )
        if graph_status == "no_path_in_indexed_graph" and coverage != "sufficient":
            raise ValueError(
                f"Candidate {candidate_id} can report no_path_in_indexed_graph only with sufficient coverage."
            )
        duplicate = row.get("duplicate_status")
        if not isinstance(duplicate, str) or duplicate not in DUPLICATE_LABELS:
            raise ValueError(
                f"Candidate {candidate_id} has an unsupported duplicate_status."
            )
        topical = row.get("topical_relation")
        if not isinstance(topical, str) or topical not in TOPICAL_LABELS:
            raise ValueError(
                f"Candidate {candidate_id} has an unsupported topical_relation."
            )
        evidence = row.get("review_evidence")
        if not isinstance(evidence, list) or not evidence:
            raise ValueError(
                f"Candidate {candidate_id} review_evidence must contain one or more references."
            )
        normalized_evidence = sorted(
            {
                _text(value, f"candidate {candidate_id} review evidence")
                for value in evidence
            }
        )
        candidates.append(
            {
                "candidate_id": candidate_id,
                "left_work_id": left,
                "right_work_id": right,
                "source_ids": normalized_sources,
                "semantic_method": semantic_method,
                "semantic_score": semantic_score,
                "graph_distance_status": graph_status,
                "citation_path_length": path_length,
                "coverage_status": coverage,
                "duplicate_status": duplicate,
                "topical_relation": topical,
                "reviewer": _text(
                    row.get("reviewer"), f"candidate {candidate_id} reviewer"
                ),
                "reviewed_at": _timestamp(
                    row.get("reviewed_at"), f"candidate {candidate_id} reviewed_at"
                ),
                "review_evidence": normalized_evidence,
            }
        )
    if not candidates:
        raise ValueError(
            "The candidate file must contain at least one reviewed candidate."
        )
    if len(candidates) > MAX_CANDIDATES:
        raise ValueError(
            f"The candidate file exceeds the {MAX_CANDIDATES} candidate limit."
        )
    return normalized_manifest, candidates, _sha256(raw)


def _counts(values: list[str]) -> dict[str, int]:
    return dict(sorted(Counter(values).items()))


def evaluate_discovery_candidates(
    input_file: Path, output_file: Path, include_candidate_details: bool = False
) -> dict[str, Any]:
    """Summarize caller-reviewed semantic-citation candidates without ranking claims."""
    input_file, output_file = Path(input_file), Path(output_file)
    if output_file.exists():
        raise FileExistsError(f"Evaluation output already exists: {output_file}.")
    manifest, candidates, input_sha256 = _read_candidates(input_file)
    evaluation_inputs: dict[str, str | bool] = {
        "inputSha256": input_sha256,
        "evaluatorVersion": EVALUATOR_VERSION,
    }
    if include_candidate_details:
        evaluation_inputs["includeCandidateDetails"] = True
    evaluation_id = _sha256(
        json.dumps(
            evaluation_inputs, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
    )
    report = {
        "schema_version": SCHEMA_VERSION,
        "evaluation_id": evaluation_id,
        "evaluated_at": datetime.now(UTC).isoformat(),
        "evaluator_version": EVALUATOR_VERSION,
        "candidate_set": manifest,
        "input_file_sha256": input_sha256,
        **(
            {
                "configuration": {"include_candidate_details": True},
                "candidate_details": sorted(
                    candidates, key=lambda row: row["candidate_id"]
                ),
            }
            if include_candidate_details
            else {}
        ),
        "summary": {
            "candidate_count": len(candidates),
            "duplicate_status": _counts(
                [row["duplicate_status"] for row in candidates]
            ),
            "topical_relation": _counts(
                [row["topical_relation"] for row in candidates]
            ),
            "graph_distance_status": _counts(
                [row["graph_distance_status"] for row in candidates]
            ),
            "coverage_status": _counts([row["coverage_status"] for row in candidates]),
            "semantic_score_status": _counts(
                [
                    "available" if row["semantic_score"] is not None else "not_assessed"
                    for row in candidates
                ]
            ),
            "coverage_by_duplicate_status": {
                coverage: _counts(
                    [
                        row["duplicate_status"]
                        for row in candidates
                        if row["coverage_status"] == coverage
                    ]
                )
                for coverage in sorted(COVERAGE_STATUSES)
                if any(row["coverage_status"] == coverage for row in candidates)
            },
            "graph_distance_by_duplicate_status": {
                status: _counts(
                    [
                        row["duplicate_status"]
                        for row in candidates
                        if row["graph_distance_status"] == status
                    ]
                )
                for status in sorted(GRAPH_DISTANCE_STATUSES)
                if any(row["graph_distance_status"] == status for row in candidates)
            },
            "graph_distance_by_topical_relation": {
                status: _counts(
                    [
                        row["topical_relation"]
                        for row in candidates
                        if row["graph_distance_status"] == status
                    ]
                )
                for status in sorted(GRAPH_DISTANCE_STATUSES)
                if any(row["graph_distance_status"] == status for row in candidates)
            },
        },
        "limitations": [
            "Counts describe only caller-supplied reviewed candidates and do not estimate corpus-wide quality or coverage.",
            "Unknown labels and insufficient coverage remain unknown and are not counted as negative findings.",
            "Graph-distance statuses describe only the indexed graph and configured path-search limits.",
            "Semantic scores are copied from the candidate input; this evaluator does not calibrate or validate them.",
            "Reviewed candidates are exploratory and do not establish neglected, replicated, or absent science.",
        ],
    }
    output_file.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output_file.name}.", suffix=".tmp", dir=output_file.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(
                report,
                stream,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
                allow_nan=False,
            )
            stream.write("\n")
        if output_file.exists():
            raise FileExistsError(f"Evaluation output already exists: {output_file}.")
        os.link(temporary_name, output_file)
    finally:
        Path(temporary_name).unlink(missing_ok=True)
    return report
