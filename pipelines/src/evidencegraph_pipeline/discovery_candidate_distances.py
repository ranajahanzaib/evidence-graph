from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import Counter, deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
EVALUATOR_VERSION = "1.0.0"
MAX_FILE_BYTES = 100_000_000
MAX_RECORDS = 1_000_000
MAX_CANDIDATES = 10_000
MAX_PATH_DEPTH = 32


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string.")
    return value.strip()


def _read_jsonl(path: Path, label: str) -> tuple[bytes, list[dict[str, Any]]]:
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"{label} file exceeds the {MAX_FILE_BYTES}-byte limit.")
        lines = raw.decode("utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"Could not read UTF-8 {label} JSONL {path}.") from error
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(
                f"{label} record {line_number} is not valid JSON."
            ) from error
        if not isinstance(row, dict):
            raise TypeError(f"{label} record {line_number} must be a JSON object.")
        rows.append(row)
        if len(rows) > MAX_RECORDS + 1:
            raise ValueError(f"{label} file exceeds the {MAX_RECORDS}-record limit.")
    if not rows or rows[0].get("record_type") != "manifest":
        raise ValueError(f"The first {label} record must be a manifest.")
    if rows[0].get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported {label} schema_version; expected {SCHEMA_VERSION}."
        )
    return raw, rows


def _manifest(row: dict[str, Any], label: str) -> dict[str, Any]:
    releases = row.get("source_release_ids")
    if not isinstance(releases, list) or not releases:
        raise ValueError(
            f"{label} source_release_ids must contain one or more release IDs."
        )
    direction = row.get("citation_direction")
    if direction not in {"references", "citations"}:
        raise ValueError(f"{label} citation_direction must be references or citations.")
    retrieved_at = _text(row.get("retrieved_at"), f"{label} retrieved_at")
    try:
        timestamp = datetime.fromisoformat(retrieved_at)
    except ValueError as error:
        raise ValueError(
            f"{label} retrieved_at must be an ISO 8601 timestamp."
        ) from error
    if timestamp.tzinfo is None:
        raise ValueError(f"{label} retrieved_at must include a timezone.")
    return {
        "dataset_id": _text(row.get("dataset_id"), f"{label} dataset_id"),
        "source_release_ids": sorted(
            {_text(item, f"{label} release ID") for item in releases}
        ),
        "citation_direction": direction,
        "retrieved_at": timestamp.astimezone(UTC).isoformat(),
        "license_note": _text(row.get("license_note"), f"{label} license_note"),
    }


def _load_candidates(path: Path):
    raw, rows = _read_jsonl(path, "candidate")
    manifest_row = rows[0]
    manifest = _manifest(manifest_row, "candidate")
    scope = manifest_row.get("scope_work_ids")
    if not isinstance(scope, list) or not scope:
        raise ValueError("candidate scope_work_ids must contain one or more work IDs.")
    scope_ids = {_text(item, "candidate scope_work_ids item") for item in scope}
    graph_complete = manifest_row.get("graph_complete")
    if not isinstance(graph_complete, bool):
        raise TypeError("candidate graph_complete must be a boolean.")
    candidates = []
    seen_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    for index, row in enumerate(rows[1:], start=2):
        if row.get("record_type") != "candidate":
            raise ValueError(
                f"Candidate record {index} must have record_type 'candidate'."
            )
        candidate_id = _text(row.get("candidate_id"), f"candidate {index} candidate_id")
        source = _text(row.get("source_work_id"), f"candidate {index} source_work_id")
        target = _text(row.get("target_work_id"), f"candidate {index} target_work_id")
        if source == target:
            raise ValueError(
                f"Candidate {candidate_id} cannot compare a work with itself."
            )
        if candidate_id in seen_ids:
            raise ValueError(f"Duplicate candidate_id: {candidate_id}.")
        pair = tuple(sorted((source, target)))
        if pair in seen_pairs:
            raise ValueError(f"Duplicate candidate work pair: {pair[0]}, {pair[1]}.")
        seen_ids.add(candidate_id)
        seen_pairs.add(pair)
        ids = row.get("source_ids")
        if not isinstance(ids, list) or not ids:
            raise ValueError(
                f"Candidate {candidate_id} source_ids must contain one or more IDs."
            )
        candidates.append(
            {
                "candidate_id": candidate_id,
                "source_work_id": source,
                "target_work_id": target,
                "source_ids": sorted(
                    {_text(item, f"candidate {candidate_id} source ID") for item in ids}
                ),
            }
        )
    if not candidates:
        raise ValueError("The candidate file must contain at least one candidate.")
    if len(candidates) > MAX_CANDIDATES:
        raise ValueError(
            f"The candidate file exceeds the {MAX_CANDIDATES}-candidate limit."
        )
    return manifest, scope_ids, graph_complete, candidates, _sha256(raw)


def _load_edges(path: Path):
    raw, rows = _read_jsonl(path, "edge")
    manifest = _manifest(rows[0], "edge")
    adjacency: dict[str, set[str]] = {}
    seen: set[tuple[str, str]] = set()
    for index, row in enumerate(rows[1:], start=2):
        if row.get("record_type") != "edge":
            raise ValueError(f"Edge record {index} must have record_type 'edge'.")
        source = _text(row.get("source_work_id"), f"edge {index} source_work_id")
        target = _text(row.get("target_work_id"), f"edge {index} target_work_id")
        ids = row.get("source_ids")
        if not isinstance(ids, list) or not ids:
            raise ValueError(f"Edge {index} source_ids must contain one or more IDs.")
        for item in ids:
            _text(item, f"edge {index} source ID")
        edge = (source, target)
        if edge in seen:
            continue
        seen.add(edge)
        adjacency.setdefault(source, set()).add(target)
    if len(seen) > MAX_RECORDS:
        raise ValueError(f"Edge file exceeds the {MAX_RECORDS}-edge limit.")
    return manifest, adjacency, _sha256(raw)


def _shortest_path(
    adjacency: dict[str, set[str]], source: str, target: str, max_depth: int
):
    queue = deque([(source, [source])])
    visited = {source}
    hit_depth_limit = False
    while queue:
        current, path = queue.popleft()
        depth = len(path) - 1
        neighbors = sorted(adjacency.get(current, set()))
        if depth >= max_depth:
            if any(neighbor not in visited for neighbor in neighbors):
                hit_depth_limit = True
            continue
        for neighbor in neighbors:
            if neighbor == target:
                return [*path, neighbor], hit_depth_limit
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append((neighbor, [*path, neighbor]))
    return None, hit_depth_limit


def assess_discovery_candidate_distances(
    candidates_file: Path,
    edges_file: Path,
    output_file: Path,
    *,
    max_depth: int = 6,
) -> dict[str, Any]:
    """Assess candidate-pair citation paths within a declared graph scope."""
    candidates_file, edges_file, output_file = map(
        Path, (candidates_file, edges_file, output_file)
    )
    if output_file.exists():
        raise FileExistsError(f"Evaluation output already exists: {output_file}.")
    if (
        isinstance(max_depth, bool)
        or not isinstance(max_depth, int)
        or not 1 <= max_depth <= MAX_PATH_DEPTH
    ):
        raise ValueError(f"max_depth must be from 1 through {MAX_PATH_DEPTH}.")
    candidate_manifest, scope, graph_complete, candidates, candidate_hash = (
        _load_candidates(candidates_file)
    )
    edge_manifest, adjacency, edge_hash = _load_edges(edges_file)
    if candidate_manifest["source_release_ids"] != edge_manifest["source_release_ids"]:
        raise ValueError("Candidate and edge source_release_ids must match.")
    if candidate_manifest["citation_direction"] != edge_manifest["citation_direction"]:
        raise ValueError("Candidate and edge citation_direction must match.")
    scoped_adjacency = {
        source: targets & scope
        for source, targets in adjacency.items()
        if source in scope and targets & scope
    }
    results = []
    for candidate in sorted(candidates, key=lambda row: row["candidate_id"]):
        source, target = candidate["source_work_id"], candidate["target_work_id"]
        result: dict[str, Any] = {
            **candidate,
            "citation_path_length": None,
            "citation_path": None,
        }
        if source not in scope or target not in scope:
            status = "insufficient_coverage"
        else:
            path, hit_depth_limit = _shortest_path(
                scoped_adjacency, source, target, max_depth
            )
            if path is not None:
                status = "distance"
                result["citation_path_length"] = len(path) - 1
                result["citation_path"] = path
            elif not graph_complete:
                status = "insufficient_coverage"
            elif hit_depth_limit:
                status = "no_path_within_limit"
            else:
                status = "no_path_in_indexed_graph"
        result["graph_distance_status"] = status
        results.append(result)
    status_counts = dict(
        sorted(Counter(row["graph_distance_status"] for row in results).items())
    )
    inputs = {
        "candidate_file_sha256": candidate_hash,
        "edge_file_sha256": edge_hash,
        "evaluator_version": EVALUATOR_VERSION,
        "max_depth": max_depth,
    }
    evaluation_id = _sha256(
        json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    )
    report = {
        "schema_version": SCHEMA_VERSION,
        "evaluation_id": evaluation_id,
        "evaluated_at": datetime.now(UTC).isoformat(),
        "evaluator_version": EVALUATOR_VERSION,
        "configuration": {
            "max_depth": max_depth,
            "path_selection": "shortest then lexicographically smallest",
        },
        "source_release_ids": candidate_manifest["source_release_ids"],
        "citation_direction": candidate_manifest["citation_direction"],
        "input_hashes": {"candidates": candidate_hash, "edges": edge_hash},
        "graph_scope": {"work_count": len(scope), "declared_complete": graph_complete},
        "summary": {
            "candidate_count": len(results),
            "graph_distance_status": status_counts,
        },
        "candidate_results": results,
        "provenance": {
            "candidate_dataset_id": candidate_manifest["dataset_id"],
            "edge_dataset_id": edge_manifest["dataset_id"],
            "candidate_retrieved_at": candidate_manifest["retrieved_at"],
            "edge_retrieved_at": edge_manifest["retrieved_at"],
            "candidate_license_note": candidate_manifest["license_note"],
            "edge_license_note": edge_manifest["license_note"],
        },
        "limitations": [
            "Results cover only supplied candidate pairs and directed edges within the declared graph scope.",
            "A no_path_within_limit result means the bounded search reached max_depth; it does not establish that no longer path exists.",
            "No path in the indexed graph is reported only when both endpoints are in scope, the supplied graph is declared complete, and the search exhausts the reachable component before max_depth.",
            "Semantic similarity does not create or imply citation edges.",
        ],
    }
    output_file.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{output_file.name}.", suffix=".tmp", dir=output_file.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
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
        os.link(temporary, output_file)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return report
