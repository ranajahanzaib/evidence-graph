from __future__ import annotations

import hashlib
import json
import os
import tempfile
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
EVALUATOR_VERSION = "1.0.0"
MAX_FILE_BYTES = 100_000_000
MAX_RECORDS = 1_000_000
MAX_PATH_DEPTH = 32


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_jsonl(path: Path) -> tuple[bytes, list[dict[str, Any]]]:
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_FILE_BYTES:
            raise ValueError(f"Input exceeds the {MAX_FILE_BYTES}-byte limit.")
        lines = raw.decode("utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"Could not read UTF-8 JSONL file {path}: {error}") from error
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}:{line_number} is not valid JSON.") from error
        if not isinstance(row, dict):
            raise TypeError(f"{path}:{line_number} must be a JSON object.")
        rows.append(row)
        if len(rows) > MAX_RECORDS + 1:
            raise ValueError(f"Input exceeds the {MAX_RECORDS}-record limit.")
    if not rows or rows[0].get("record_type") != "manifest":
        raise ValueError("The first JSONL record must be a manifest.")
    if rows[0].get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Unsupported schema_version; expected {SCHEMA_VERSION}.")
    return raw, rows


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string.")
    return value.strip()


def _manifest(row: dict[str, Any], kind: str) -> dict[str, Any]:
    releases = row.get("source_release_ids")
    if not isinstance(releases, list) or not releases:
        raise ValueError(f"{kind} source_release_ids must contain one or more release IDs.")
    normalized_releases = sorted({_text(value, f"{kind} release ID") for value in releases})
    direction = row.get("citation_direction")
    if direction not in {"references", "citations"}:
        raise ValueError(f"{kind} citation_direction must be references or citations.")
    return {
        "dataset_id": _text(row.get("dataset_id"), f"{kind} dataset_id"),
        "source_release_ids": normalized_releases,
        "citation_direction": direction,
        "retrieved_at": _text(row.get("retrieved_at"), f"{kind} retrieved_at"),
        "license_note": _text(row.get("license_note"), f"{kind} license_note"),
    }


def _load_edges(path: Path):
    raw, rows = _read_jsonl(path)
    manifest = _manifest(rows[0], "edge")
    if rows[0].get("record_type") != "manifest":
        raise ValueError("The edge input must start with a manifest.")
    edges: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    duplicates = 0
    self_edges = 0
    for index, row in enumerate(rows[1:], start=2):
        if row.get("record_type") != "edge":
            raise ValueError(f"Edge record {index} must have record_type 'edge'.")
        source = _text(row.get("source_work_id"), f"edge {index} source_work_id")
        target = _text(row.get("target_work_id"), f"edge {index} target_work_id")
        _text_list(row.get("source_ids"), f"edge {index} source_ids")
        edge = (source, target)
        if edge in seen:
            duplicates += 1
        else:
            seen.add(edge)
            edges.append(edge)
        if source == target:
            self_edges += 1
    return manifest, edges, duplicates, self_edges, _sha256(raw)


def _text_list(value: Any, field: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise ValueError(f"{field} must contain one or more values.")
    return sorted({_text(item, field) for item in value})


def _load_expectations(path: Path):
    raw, rows = _read_jsonl(path)
    manifest = _manifest(rows[0], "expectation")
    nodes = _text_list(rows[0].get("scope_work_ids"), "scope_work_ids")
    node_set = set(nodes)
    adjacency: dict[str, list[str]] = {}
    paths: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for index, row in enumerate(rows[1:], start=2):
        record_type = row.get("record_type")
        if record_type == "adjacency_expectation":
            source = _text(row.get("source_work_id"), f"expectation {index} source_work_id")
            if source not in node_set:
                raise ValueError(f"Adjacency expectation {index} source is outside scope_work_ids.")
            targets = _text_list(row.get("target_work_ids"), f"expectation {index} target_work_ids") if row.get("target_work_ids") else []
            if any(target not in node_set for target in targets):
                raise ValueError(f"Adjacency expectation {index} target is outside scope_work_ids.")
            if source in adjacency:
                raise ValueError(f"Duplicate adjacency expectation for {source}.")
            adjacency[source] = targets
        elif record_type == "path_expectation":
            query_id = _text(row.get("query_id"), f"expectation {index} query_id")
            if query_id in seen_paths:
                raise ValueError(f"Duplicate path expectation query_id: {query_id}.")
            seen_paths.add(query_id)
            source = _text(row.get("source_work_id"), f"expectation {index} source_work_id")
            target = _text(row.get("target_work_id"), f"expectation {index} target_work_id")
            if source not in node_set or target not in node_set:
                raise ValueError(f"Path expectation {query_id} endpoints must be in scope_work_ids.")
            if source == target:
                raise ValueError(f"Path expectation {query_id} must use distinct endpoints.")
            depth = row.get("max_depth")
            if not isinstance(depth, int) or isinstance(depth, bool) or not 1 <= depth <= MAX_PATH_DEPTH:
                raise ValueError(f"Path expectation {query_id} max_depth must be from 1 through {MAX_PATH_DEPTH}.")
            status = row.get("expected_status")
            if status not in {"path", "no_path_within_limit", "not_assessed", "insufficient_coverage"}:
                raise ValueError(f"Path expectation {query_id} has an unsupported expected_status.")
            expected_path = row.get("expected_path")
            if status == "path":
                if not isinstance(expected_path, list) or len(expected_path) < 2:
                    raise ValueError(f"Path expectation {query_id} requires expected_path.")
                expected_path = [_text(item, f"path expectation {query_id} path item") for item in expected_path]
                if expected_path[0] != source or expected_path[-1] != target:
                    raise ValueError(f"Path expectation {query_id} expected_path endpoints do not match.")
                if len(expected_path) - 1 > depth or any(item not in node_set for item in expected_path):
                    raise ValueError(f"Path expectation {query_id} expected_path exceeds scope or max_depth.")
            elif expected_path is not None:
                raise ValueError(f"Path expectation {query_id} may only set expected_path for status path.")
            paths.append({"query_id": query_id, "source": source, "target": target, "max_depth": depth, "expected_status": status, "expected_path": expected_path})
        else:
            raise ValueError(f"Expectation record {index} has an unsupported record_type.")
    if not adjacency and not paths:
        raise ValueError("At least one adjacency or path expectation is required.")
    return manifest, node_set, adjacency, paths, _sha256(raw)


def _bounded_path(adjacency: dict[str, set[str]], source: str, target: str, max_depth: int):
    if source == target:
        return [source]
    queue = deque([(source, [source])])
    visited = {source}
    while queue:
        current, path = queue.popleft()
        if len(path) - 1 >= max_depth:
            continue
        for neighbor in sorted(adjacency.get(current, set())):
            if neighbor == target:
                return [*path, neighbor]
            if neighbor not in visited:
                visited.add(neighbor)
                queue.append((neighbor, [*path, neighbor]))
    return None


def evaluate_graph_structure(edge_file: Path, expectation_file: Path, output_file: Path) -> dict[str, Any]:
    """Compare a directed graph export with caller-reviewed adjacency and path expectations."""
    edge_file, expectation_file, output_file = map(Path, (edge_file, expectation_file, output_file))
    if output_file.exists():
        raise FileExistsError(f"Evaluation output already exists: {output_file}.")
    edge_manifest, edges, duplicate_count, self_edge_count, edges_hash = _load_edges(edge_file)
    exp_manifest, nodes, expected_adjacency, path_expectations, exp_hash = _load_expectations(expectation_file)
    if edge_manifest["source_release_ids"] != exp_manifest["source_release_ids"]:
        raise ValueError("Edge and expectation source_release_ids must match.")
    if edge_manifest["citation_direction"] != exp_manifest["citation_direction"]:
        raise ValueError("Edge and expectation citation_direction must match.")
    in_scope_edges = {(source, target) for source, target in edges if source in nodes and target in nodes}
    out_of_scope_edges = len(edges) - len(in_scope_edges)
    actual_adjacency: dict[str, set[str]] = {node: set() for node in nodes}
    for source, target in in_scope_edges:
        actual_adjacency[source].add(target)
    adjacency_rows = []
    for source, expected in sorted(expected_adjacency.items()):
        actual = actual_adjacency[source]
        missing = sorted(set(expected) - actual)
        unexpected = sorted(actual - set(expected))
        adjacency_rows.append({"source_work_id": source, "matches": not missing and not unexpected, "expected_count": len(expected), "actual_count": len(actual), "missing_target_work_ids": missing, "unexpected_target_work_ids": unexpected})
    path_rows = []
    for query in sorted(path_expectations, key=lambda row: row["query_id"]):
        actual_path = _bounded_path(actual_adjacency, query["source"], query["target"], query["max_depth"])
        if query["expected_status"] in {"not_assessed", "insufficient_coverage"}:
            actual_status, matches = "not_assessed", None
        elif actual_path is None:
            actual_status, matches = "no_path_within_limit", query["expected_status"] == "no_path_within_limit"
        else:
            actual_status = "path"
            expected = query["expected_path"]
            matches = query["expected_status"] == "path" and len(actual_path) == len(expected) and actual_path == expected
        path_rows.append({"query_id": query["query_id"], "source_work_id": query["source"], "target_work_id": query["target"], "max_depth": query["max_depth"], "expected_status": query["expected_status"], "actual_status": actual_status, "matches": matches, "expected_path": query["expected_path"], "actual_path": actual_path})
    evaluated_paths = [row for row in path_rows if row["matches"] is not None]
    inputs = {"edge_file_sha256": edges_hash, "expectation_file_sha256": exp_hash, "evaluator_version": EVALUATOR_VERSION}
    evaluation_id = _sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode())
    report = {
        "schema_version": SCHEMA_VERSION,
        "evaluation_id": evaluation_id,
        "evaluated_at": datetime.now(UTC).isoformat(),
        "evaluator_version": EVALUATOR_VERSION,
        "configuration": {"max_path_depth": MAX_PATH_DEPTH, "path_selection": "shortest then lexicographically smallest"},
        "source_release_ids": edge_manifest["source_release_ids"],
        "citation_direction": edge_manifest["citation_direction"],
        "input_hashes": {"edges": edges_hash, "expectations": exp_hash},
        "metrics": {
            "scope_work_count": len(nodes),
            "unique_edge_count": len(edges),
            "in_scope_edge_count": len(in_scope_edges),
            "out_of_scope_edge_count": out_of_scope_edges,
            "duplicate_edge_count": duplicate_count,
            "self_edge_count": self_edge_count,
            "adjacency": {"matched": sum(row["matches"] for row in adjacency_rows), "denominator": len(adjacency_rows)},
            "paths": {"matched": sum(row["matches"] is True for row in evaluated_paths), "denominator": len(evaluated_paths), "not_assessed": len(path_rows) - len(evaluated_paths)},
            "expectation_scope": {"adjacency_work_count": len(expected_adjacency), "uncovered_work_count": len(nodes - set(expected_adjacency))},
        },
        "adjacency_results": adjacency_rows,
        "path_results": path_rows,
        "provenance": {"edge_dataset_id": edge_manifest["dataset_id"], "expectation_dataset_id": exp_manifest["dataset_id"], "edge_retrieved_at": edge_manifest["retrieved_at"], "expectations_retrieved_at": exp_manifest["retrieved_at"], "edge_license_note": edge_manifest["license_note"], "expectation_license_note": exp_manifest["license_note"]},
        "limitations": ["Results cover only supplied edge and expectation files and the declared scope_work_ids.", "A no_path_within_limit result does not show that no path exists outside the supplied graph or configured depth.", "Not-assessed and insufficient-coverage expectations are excluded from path accuracy denominators.", "Edges outside scope are counted but excluded from adjacency and path checks; no relationships are inferred from textual or semantic similarity."],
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
