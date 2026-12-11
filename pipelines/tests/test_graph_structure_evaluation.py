from __future__ import annotations

import json

import pytest
from evidencegraph_pipeline.cli import app
from evidencegraph_pipeline.graph_structure_evaluation import evaluate_graph_structure
from typer.testing import CliRunner


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
    return path


def _inputs(tmp_path, edges=None, expectations=None):
    edge_rows = [
        {"record_type": "manifest", "schema_version": 1, "dataset_id": "observed", "source_release_ids": ["release-1"], "citation_direction": "references", "retrieved_at": "2026-01-01T00:00:00Z", "license_note": "test fixture"},
        {"record_type": "edge", "source_work_id": "a", "target_work_id": "b", "source_ids": ["edge-a-b"]},
        {"record_type": "edge", "source_work_id": "a", "target_work_id": "b", "source_ids": ["edge-a-b-copy"]},
        {"record_type": "edge", "source_work_id": "b", "target_work_id": "c", "source_ids": ["edge-b-c"]},
        {"record_type": "edge", "source_work_id": "c", "target_work_id": "c", "source_ids": ["edge-c-c"]},
        {"record_type": "edge", "source_work_id": "outside", "target_work_id": "a", "source_ids": ["edge-outside-a"]},
    ]
    expectation_rows = [
        {"record_type": "manifest", "schema_version": 1, "dataset_id": "reviewed", "source_release_ids": ["release-1"], "citation_direction": "references", "retrieved_at": "2026-01-02T00:00:00Z", "license_note": "test fixture", "scope_work_ids": ["a", "b", "c", "d"]},
        {"record_type": "adjacency_expectation", "source_work_id": "a", "target_work_ids": ["b"]},
        {"record_type": "adjacency_expectation", "source_work_id": "b", "target_work_ids": ["c"]},
        {"record_type": "adjacency_expectation", "source_work_id": "d", "target_work_ids": []},
        {"record_type": "path_expectation", "query_id": "path-a-c", "source_work_id": "a", "target_work_id": "c", "max_depth": 2, "expected_status": "path", "expected_path": ["a", "b", "c"]},
        {"record_type": "path_expectation", "query_id": "path-a-d", "source_work_id": "a", "target_work_id": "d", "max_depth": 2, "expected_status": "no_path_within_limit", "expected_path": None},
        {"record_type": "path_expectation", "query_id": "unreviewed", "source_work_id": "a", "target_work_id": "d", "max_depth": 2, "expected_status": "insufficient_coverage", "expected_path": None},
    ]
    return (
        _write_jsonl(tmp_path / "edges.jsonl", edge_rows if edges is None else edges),
        _write_jsonl(tmp_path / "expectations.jsonl", expectation_rows if expectations is None else expectations),
    )


def test_report_checks_directed_adjacency_paths_scope_and_provenance(tmp_path):
    edges, expectations = _inputs(tmp_path)

    report = evaluate_graph_structure(edges, expectations, tmp_path / "report.json")

    assert report["citation_direction"] == "references"
    assert report["source_release_ids"] == ["release-1"]
    assert report["metrics"] == {
        "scope_work_count": 4,
        "unique_edge_count": 4,
        "in_scope_edge_count": 3,
        "out_of_scope_edge_count": 1,
        "duplicate_edge_count": 1,
        "self_edge_count": 1,
        "adjacency": {"matched": 3, "denominator": 3},
        "paths": {"matched": 2, "denominator": 2, "not_assessed": 1},
        "expectation_scope": {"adjacency_work_count": 3, "uncovered_work_count": 1},
    }
    assert report["path_results"][0]["actual_path"] == ["a", "b", "c"]
    assert report["path_results"][-1]["matches"] is None
    assert report["adjacency_results"][0]["matches"] is True
    assert json.loads((tmp_path / "report.json").read_text()) == report
    assert len(report["input_hashes"]["edges"]) == 64


def test_path_search_is_bounded_and_deterministic(tmp_path):
    edges, expectations = _inputs(tmp_path)
    rows = [json.loads(line) for line in edges.read_text().splitlines()]
    rows = [row for row in rows if row.get("target_work_id") != "c"]
    _write_jsonl(edges, rows)
    expectation_rows = [json.loads(line) for line in expectations.read_text().splitlines()]
    path_row = next(row for row in expectation_rows if row.get("query_id") == "path-a-c")
    path_row.update(max_depth=1, expected_status="no_path_within_limit", expected_path=None)
    _write_jsonl(expectations, expectation_rows)

    report = evaluate_graph_structure(edges, expectations, tmp_path / "report.json")

    path = next(row for row in report["path_results"] if row["query_id"] == "path-a-c")
    assert path["actual_status"] == "no_path_within_limit"
    assert path["matches"] is True


def test_reversed_edges_and_incorrect_path_expectations_are_reported(tmp_path):
    edges, expectations = _inputs(tmp_path)
    edge_rows = [json.loads(line) for line in edges.read_text().splitlines()]
    edge_rows = [
        ({**row, "source_work_id": "b", "target_work_id": "a"} if row.get("source_work_id") == "a" and row.get("target_work_id") == "b" else row)
        for row in edge_rows
    ]
    _write_jsonl(edges, edge_rows)
    expectation_rows = [json.loads(line) for line in expectations.read_text().splitlines()]
    path_row = next(row for row in expectation_rows if row.get("query_id") == "path-a-c")
    path_row["expected_path"] = ["a", "c"]
    _write_jsonl(expectations, expectation_rows)

    report = evaluate_graph_structure(edges, expectations, tmp_path / "report.json")

    assert report["adjacency_results"][0]["matches"] is False
    path = next(row for row in report["path_results"] if row["query_id"] == "path-a-c")
    assert path["actual_path"] is None
    assert path["matches"] is False


def test_identical_inputs_have_stable_evaluation_id(tmp_path):
    edges, expectations = _inputs(tmp_path)
    first = evaluate_graph_structure(edges, expectations, tmp_path / "first.json")
    second = evaluate_graph_structure(edges, expectations, tmp_path / "second.json")
    assert first["evaluation_id"] == second["evaluation_id"]


@pytest.mark.parametrize(
    "change, message",
    [
        ({"citation_direction": "similarity"}, "citation_direction must be"),
        ({"source_release_ids": ["other-release"]}, "source_release_ids must match"),
    ],
)
def test_incompatible_input_manifests_are_rejected(tmp_path, change, message):
    edges, expectations = _inputs(tmp_path)
    rows = [json.loads(line) for line in edges.read_text().splitlines()]
    rows[0].update(change)
    _write_jsonl(edges, rows)
    with pytest.raises(ValueError, match=message):
        evaluate_graph_structure(edges, expectations, tmp_path / "report.json")


def test_duplicate_adjacency_expectations_are_rejected(tmp_path):
    edges, expectations = _inputs(tmp_path)
    rows = [json.loads(line) for line in expectations.read_text().splitlines()]
    rows.insert(2, rows[1].copy())
    _write_jsonl(expectations, rows)
    with pytest.raises(ValueError, match="Duplicate adjacency expectation"):
        evaluate_graph_structure(edges, expectations, tmp_path / "report.json")


def test_cli_writes_graph_structure_report(tmp_path):
    edges, expectations = _inputs(tmp_path)
    output = tmp_path / "report.json"
    result = CliRunner().invoke(
        app,
        ["evaluate-graph-structure", "--edges", str(edges), "--expectations", str(expectations), "--output", str(output)],
    )
    assert result.exit_code == 0, result.output
    assert "adjacency: 3/3" in result.output
    assert json.loads(output.read_text())["metrics"]["paths"]["matched"] == 2
