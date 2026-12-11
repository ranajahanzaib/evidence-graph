from __future__ import annotations

import json

import pytest
from evidencegraph_pipeline.citation_retrieval_evaluation import (
    evaluate_citation_retrieval,
)
from evidencegraph_pipeline.cli import app
from typer.testing import CliRunner


def _jsonl(path, rows):
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))
    return path


def _training_inventory(path, work_ids):
    rows = [
        {
            "record_type": "manifest",
            "schema_version": 1,
            "training_set_id": "fixture-training-set",
            "source": "unit-test fixture",
            "source_release_ids": ["fixture-release"],
            "recorded_at": "2026-12-01T00:00:00Z",
            "inventory_method": "explicit work ID list",
            "license_note": "test fixture; no research data",
        },
        *({"record_type": "work", "work_id": work_id} for work_id in work_ids),
    ]
    return _jsonl(path, rows)


def _inputs(
    tmp_path,
    *,
    run_direction="references",
    judgment_direction="references",
    run_release="release-test",
    judgment_release="release-test",
    query_work_id="work-q",
    judgment_query_work_id=None,
):
    judgment_query_work_id = judgment_query_work_id or query_work_id
    rankings = _jsonl(
        tmp_path / "citation-rankings.jsonl",
        [
            {
                "record_type": "manifest",
                "schema_version": 1,
                "run_id": "fixture-citation-run",
                "dataset_release_id": run_release,
                "retrieval_method": "indexed_citation_adjacency",
                "citation_direction": run_direction,
                "retrieval_config": {"page_limit": 10},
                "retrieved_at": "2026-12-01T00:00:00Z",
                "license_note": "test fixture; no research data",
            },
            {
                "record_type": "query",
                "query_id": "q1",
                "query_work_id": query_work_id,
                "work_ids": ["work-b", "work-a"],
            },
            {
                "record_type": "query",
                "query_id": "q2",
                "query_work_id": "work-r",
                "work_ids": ["work-d"],
            },
        ],
    )
    judgments = _jsonl(
        tmp_path / "citation-judgments.jsonl",
        [
            {
                "record_type": "manifest",
                "schema_version": 1,
                "judgment_set_id": "fixture-citation-judgments",
                "dataset_release_id": judgment_release,
                "citation_direction": judgment_direction,
                "review_method": "unit test directed edge labels",
                "retrieved_at": "2026-12-01T00:00:00Z",
                "reviewed_at": "2026-12-02T00:00:00Z",
                "license_note": "test fixture; no research data",
            },
            {
                "record_type": "query_judgments",
                "query_id": "q1",
                "query_work_id": judgment_query_work_id,
                "judgments": [
                    {
                        "work_id": "work-a",
                        "relevance": 1,
                        "source_ids": ["openalex-edge-1"],
                    },
                    {
                        "work_id": "work-b",
                        "relevance": 0,
                        "source_ids": ["review-record-2"],
                    },
                ],
            },
            {
                "record_type": "query_judgments",
                "query_id": "q2",
                "query_work_id": "work-r",
                "judgments": [
                    {
                        "work_id": "work-e",
                        "relevance": 1,
                        "source_ids": ["openalex-edge-3"],
                    }
                ],
            },
        ],
    )
    return rankings, judgments


def test_metrics_preserve_direction_provenance_and_denominators(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    report = evaluate_citation_retrieval(
        rankings, judgments, tmp_path / "report.json", ks=[1, 2]
    )

    assert report["ranking_run"]["citation_direction"] == "references"
    assert report["judgment_set"]["citation_direction"] == "references"
    assert report["metrics"]["mean_reciprocal_rank"]["value"] == 0.25
    assert report["metrics"]["precision_at_k"]["2"]["value"] == 0.25
    assert (
        report["metrics"]["precision_at_k"]["2"]["precision_denominator_per_query"] == 2
    )
    assert report["metrics"]["recall_at_k"]["2"]["value"] == 0.5
    assert report["metrics"]["recall_at_k"]["2"]["denominator_queries"] == 2
    assert report["metrics"]["ndcg_at_k"]["2"]["value"] == pytest.approx(
        1 / (2 * 1.584962500721156)
    )
    assert report["metrics"]["judgment_coverage_at_k"]["2"] == {
        "value": round(2 / 3, 12),
        "judged_result_count": 2,
        "returned_result_count": 3,
    }
    assert report["judgment_source_ids"]["q1"]["work-a"] == ["openalex-edge-1"]
    assert report["ranking_file_sha256"]
    assert report["judgment_file_sha256"]
    assert json.loads((tmp_path / "report.json").read_text()) == report


def test_optional_per_query_metrics_are_available_for_citation_retrieval(tmp_path):
    rankings, judgments = _inputs(tmp_path)

    report = evaluate_citation_retrieval(
        rankings,
        judgments,
        tmp_path / "report.json",
        ks=[2],
        include_per_query=True,
    )

    per_query = report["metrics"]["per_query"]
    assert per_query["q1"]["mean_reciprocal_rank"]["first_relevant_rank"] == 2
    assert per_query["q1"]["recall_at_k"]["2"]["value"] == 1.0
    assert per_query["q2"]["recall_at_k"]["2"]["value"] == 0.0
    assert report["configuration"]["per_query_metrics"] is True


def test_citation_report_audits_exact_training_overlap(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    training = _training_inventory(
        tmp_path / "training.jsonl", ["work-q", "work-b", "work-a"]
    )

    report = evaluate_citation_retrieval(
        rankings,
        judgments,
        tmp_path / "report.json",
        ks=[2],
        training_file=training,
    )

    overlap = report["training_overlap"]
    assert overlap["status"] == "assessed"
    assert overlap["query_work_overlap"]["overlap_count"] == 1
    assert overlap["query_work_overlap"]["overlap_sample"] == ["work-q"]
    assert overlap["returned_work_overlap"]["overlap_count"] == 2
    assert overlap["returned_work_overlap"]["overlap_sample"] == ["work-a", "work-b"]


@pytest.mark.parametrize(
    "kwargs,match",
    [
        (
            {"run_direction": "references", "judgment_direction": "citations"},
            "same citation_direction",
        ),
        (
            {"run_release": "release-a", "judgment_release": "release-b"},
            "same dataset_release_id",
        ),
        ({"judgment_query_work_id": "other-work"}, "query_work_id values must match"),
    ],
)
def test_rejects_direction_and_query_work_mismatches(tmp_path, kwargs, match):
    rankings, judgments = _inputs(tmp_path, **kwargs)
    with pytest.raises(ValueError, match=match):
        evaluate_citation_retrieval(rankings, judgments, tmp_path / "report.json")


@pytest.mark.parametrize("invalid_relevance", [True, 2, "1"])
def test_rejects_non_binary_citation_judgments(tmp_path, invalid_relevance):
    rankings, judgments = _inputs(tmp_path)
    rows = [json.loads(line) for line in judgments.read_text().splitlines()]
    rows[1]["judgments"][0]["relevance"] = invalid_relevance
    _jsonl(judgments, rows)
    with pytest.raises(ValueError, match="must be 0 or 1"):
        evaluate_citation_retrieval(rankings, judgments, tmp_path / "report.json")


@pytest.mark.parametrize("kind", ["run", "judgments"])
def test_rejects_repeated_query_work_ids(tmp_path, kind):
    rankings, judgments = _inputs(tmp_path)
    path = rankings if kind == "run" else judgments
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    rows[2]["query_work_id"] = rows[1]["query_work_id"]
    _jsonl(path, rows)
    with pytest.raises(ValueError, match="repeats a query_work_id"):
        evaluate_citation_retrieval(rankings, judgments, tmp_path / "report.json")


def test_cli_writes_report_and_does_not_overwrite(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    output = tmp_path / "report.json"
    training = _training_inventory(tmp_path / "training.jsonl", ["work-q"])
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "evaluate-citation-retrieval",
            "--rankings",
            str(rankings),
            "--judgments",
            str(judgments),
            "--training-works",
            str(training),
            "--output",
            str(output),
            "--ks",
            "1,2",
            "--include-per-query",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "queries: 2" in result.output
    assert "per_query" in json.loads(output.read_text())["metrics"]
    rerun = runner.invoke(
        app,
        [
            "evaluate-citation-retrieval",
            "--rankings",
            str(rankings),
            "--judgments",
            str(judgments),
            "--output",
            str(output),
        ],
    )
    assert rerun.exit_code == 1
    assert "already exists" in rerun.output


def test_evaluation_id_is_stable_for_identical_inputs(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    first = evaluate_citation_retrieval(
        rankings, judgments, tmp_path / "first.json", ks=[1, 2]
    )
    second = evaluate_citation_retrieval(
        rankings, judgments, tmp_path / "second.json", ks=[1, 2]
    )
    assert first["evaluation_id"] == second["evaluation_id"]
