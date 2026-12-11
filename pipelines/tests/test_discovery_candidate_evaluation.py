from __future__ import annotations

import json

import pytest
from evidencegraph_pipeline.cli import app
from evidencegraph_pipeline.discovery_candidate_evaluation import (
    evaluate_discovery_candidates,
)
from typer.testing import CliRunner


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
    return path


def _candidate_file(path, candidates=None):
    rows = [
        {
            "record_type": "manifest",
            "schema_version": 1,
            "candidate_set_id": "candidate-set-test-only",
            "source_release_ids": ["release-a", "release-b"],
            "retrieval_method": "unit-test fixture",
            "retrieved_at": "2026-01-01T00:00:00Z",
            "review_method": "unit-test fixture",
            "license_note": "test fixture; no research data",
        }
    ]
    if candidates is None:
        candidates = [
            {
                "record_type": "candidate",
                "candidate_id": "candidate-1",
                "left_work_id": "provider::work-a",
                "right_work_id": "provider::work-b",
                "source_ids": ["provider::record-a", "provider::record-b"],
                "semantic_method": "test-only cosine fixture",
                "semantic_score": 0.8,
                "graph_distance_status": "distance",
                "citation_path_length": 3,
                "coverage_status": "sufficient",
                "duplicate_status": "not_duplicate",
                "topical_relation": "related",
                "reviewer": "test-reviewer",
                "reviewed_at": "2026-01-02T00:00:00Z",
                "review_evidence": ["test-only evidence reference"],
            },
            {
                "record_type": "candidate",
                "candidate_id": "candidate-2",
                "left_work_id": "provider::work-c",
                "right_work_id": "provider::work-d",
                "source_ids": ["provider::record-c"],
                "semantic_method": "test-only cosine fixture",
                "semantic_score": None,
                "graph_distance_status": "insufficient_coverage",
                "citation_path_length": None,
                "coverage_status": "insufficient",
                "duplicate_status": "unknown",
                "topical_relation": "unknown",
                "reviewer": "test-reviewer",
                "reviewed_at": "2026-01-02T00:00:00Z",
                "review_evidence": ["test-only evidence reference"],
            },
        ]
    _write_jsonl(path, [*rows, *candidates])
    return path


def test_report_summarizes_labels_coverage_and_provenance(tmp_path):
    input_file = _candidate_file(tmp_path / "candidates.jsonl")
    output = tmp_path / "report.json"

    report = evaluate_discovery_candidates(input_file, output)

    assert report["schema_version"] == 1
    assert report["candidate_set"]["source_release_ids"] == ["release-a", "release-b"]
    assert len(report["input_file_sha256"]) == 64
    assert report["summary"] == {
        "candidate_count": 2,
        "duplicate_status": {"not_duplicate": 1, "unknown": 1},
        "topical_relation": {"related": 1, "unknown": 1},
        "graph_distance_status": {"distance": 1, "insufficient_coverage": 1},
        "coverage_status": {"insufficient": 1, "sufficient": 1},
        "semantic_score_status": {"available": 1, "not_assessed": 1},
        "coverage_by_duplicate_status": {
            "insufficient": {"unknown": 1},
            "sufficient": {"not_duplicate": 1},
        },
        "graph_distance_by_duplicate_status": {
            "distance": {"not_duplicate": 1},
            "insufficient_coverage": {"unknown": 1},
        },
        "graph_distance_by_topical_relation": {
            "distance": {"related": 1},
            "insufficient_coverage": {"unknown": 1},
        },
    }
    assert (
        "not establish neglected, replicated, or absent science"
        in report["limitations"][-1]
    )
    assert json.loads(output.read_text()) == report


def test_identical_input_has_stable_evaluation_id(tmp_path):
    input_file = _candidate_file(tmp_path / "candidates.jsonl")

    first = evaluate_discovery_candidates(input_file, tmp_path / "first.json")
    second = evaluate_discovery_candidates(input_file, tmp_path / "second.json")

    assert first["evaluation_id"] == second["evaluation_id"]


def test_refuses_to_overwrite_report(tmp_path):
    input_file = _candidate_file(tmp_path / "candidates.jsonl")
    output = tmp_path / "report.json"
    output.write_text("existing")

    with pytest.raises(FileExistsError, match="already exists"):
        evaluate_discovery_candidates(input_file, output)


@pytest.mark.parametrize(
    "change, message",
    [
        ({"citation_path_length": None}, "requires citation_path_length"),
        (
            {
                "graph_distance_status": "not_assessed",
                "coverage_status": "sufficient",
                "citation_path_length": 2,
            },
            "only set citation_path_length",
        ),
        ({"duplicate_status": "not sure"}, "unsupported duplicate_status"),
        ({"topical_relation": "unknownish"}, "unsupported topical_relation"),
        (
            {
                "graph_distance_status": "no_path_in_indexed_graph",
                "coverage_status": "insufficient",
                "citation_path_length": None,
            },
            "only with sufficient coverage",
        ),
        ({"source_ids": []}, "source_ids must contain"),
        ({"semantic_score": float("nan")}, "finite number"),
    ],
)
def test_invalid_candidate_evidence_is_rejected(tmp_path, change, message):
    candidate = _candidate_file(tmp_path / "candidates.jsonl")
    rows = [json.loads(line) for line in candidate.read_text().splitlines()]
    rows[1].update(change)
    _write_jsonl(candidate, rows)

    with pytest.raises((ValueError, TypeError), match=message):
        evaluate_discovery_candidates(candidate, tmp_path / "report.json")


def test_duplicate_work_pairs_are_rejected_without_order_sensitivity(tmp_path):
    candidate = _candidate_file(tmp_path / "candidates.jsonl")
    rows = [json.loads(line) for line in candidate.read_text().splitlines()]
    rows[2]["left_work_id"], rows[2]["right_work_id"] = (
        rows[1]["right_work_id"],
        rows[1]["left_work_id"],
    )

    _write_jsonl(candidate, rows)

    with pytest.raises(ValueError, match="Duplicate candidate work pair"):
        evaluate_discovery_candidates(candidate, tmp_path / "report.json")


def test_cli_writes_review_summary(tmp_path):
    input_file = _candidate_file(tmp_path / "candidates.jsonl")
    output = tmp_path / "report.json"

    result = CliRunner().invoke(
        app,
        [
            "evaluate-discovery-candidates",
            "--candidates",
            str(input_file),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "reviewed candidates: 2" in result.output
    assert json.loads(output.read_text())["summary"]["candidate_count"] == 2
