from __future__ import annotations

import json

import pytest
from evidencegraph_pipeline.cli import app
from evidencegraph_pipeline.retrieval_evaluation import evaluate_semantic_retrieval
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
            "recorded_at": "2026-01-01T00:00:00Z",
            "inventory_method": "explicit work ID list",
            "license_note": "test fixture; no research data",
        },
        *({"record_type": "work", "work_id": work_id} for work_id in work_ids),
    ]
    return _jsonl(path, rows)


def _inputs(tmp_path, *, run_release="release-test", judgment_release="release-test", judgments=None):
    rankings = _jsonl(
        tmp_path / "rankings.jsonl",
        [
            {
                "record_type": "manifest",
                "schema_version": 1,
                "run_id": "fixture-run",
                "dataset_release_id": run_release,
                "retrieval_method": "semantic_exact",
                "embedding_space_id": "a" * 64,
                "retrieval_config": {"metric": "cosine", "limit": 10},
                "retrieved_at": "2026-01-01T00:00:00Z",
                "license_note": "test fixture; no research data",
            },
            {"record_type": "query", "query_id": "q1", "query_text": "fixture query one", "work_ids": ["work-a"]},
            {"record_type": "query", "query_id": "q2", "query_text": "fixture query two", "work_ids": ["work-c"]},
        ],
    )
    judgment_rows = [
        {
            "record_type": "manifest",
            "schema_version": 1,
            "judgment_set_id": "fixture-judgments",
            "dataset_release_id": judgment_release,
            "review_method": "unit test labels",
            "retrieved_at": "2026-01-01T00:00:00Z",
            "reviewed_at": "2026-01-02T00:00:00Z",
            "license_note": "test fixture; no research data",
        },
        *(
            judgments
            or [
                {"record_type": "query_judgments", "query_id": "q1", "judgments": [{"work_id": "work-a", "relevance": 3}, {"work_id": "work-b", "relevance": 2}]},
                {"record_type": "query_judgments", "query_id": "q2", "judgments": [{"work_id": "work-c", "relevance": 0}]},
            ]
        ),
    ]
    labels = _jsonl(tmp_path / "judgments.jsonl", judgment_rows)
    return rankings, labels


def test_metrics_include_explicit_macro_denominators_and_provenance(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    report = evaluate_semantic_retrieval(rankings, judgments, tmp_path / "report.json", ks=[1, 3])

    assert report["metrics"]["mean_reciprocal_rank"] == {
        "value": 0.5,
        "sum_per_query": 1.0,
        "denominator_queries": 2,
    }
    assert report["metrics"]["precision_at_k"]["1"]["value"] == 0.5
    assert report["metrics"]["precision_at_k"]["3"]["precision_denominator_per_query"] == 3
    assert report["metrics"]["recall_at_k"]["1"]["value"] == 0.5
    assert report["metrics"]["recall_at_k"]["1"]["denominator_queries"] == 1
    assert report["metrics"]["ndcg_at_k"]["1"]["value"] == 1.0
    assert report["metrics"]["judgment_coverage_at_k"]["1"] == {
        "value": 1.0,
        "judged_result_count": 2,
        "returned_result_count": 2,
    }
    assert "per_query" not in report["metrics"]
    assert report["ranking_file_sha256"]
    assert json.loads((tmp_path / "report.json").read_text()) == report


def test_optional_per_query_metrics_preserve_denominators_and_unknowns(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    rows = [json.loads(line) for line in rankings.read_text().splitlines()]
    rows[1]["work_ids"] = ["work-a", "unjudged-work"]
    rows[2]["work_ids"] = []
    _jsonl(rankings, rows)

    report = evaluate_semantic_retrieval(rankings, judgments, tmp_path / "report.json", ks=[2], include_per_query=True)
    aggregate = evaluate_semantic_retrieval(
        rankings, judgments, tmp_path / "aggregate.json", ks=[2]
    )

    per_query = report["metrics"]["per_query"]
    assert list(per_query) == ["q1", "q2"]
    assert per_query["q1"]["mean_reciprocal_rank"] == {
        "value": 1.0,
        "first_relevant_rank": 1,
        "denominator_queries": 1,
    }
    assert per_query["q1"]["precision_at_k"]["2"]["value"] == 0.5
    assert per_query["q1"]["recall_at_k"]["2"] == {
        "value": 0.5,
        "relevant_retrieved_count": 1,
        "relevant_judgment_count": 2,
    }
    assert per_query["q1"]["judgment_coverage_at_k"]["2"] == {
        "value": 0.5,
        "judged_result_count": 1,
        "returned_result_count": 2,
    }
    assert per_query["q2"]["mean_reciprocal_rank"] == {
        "value": 0.0,
        "first_relevant_rank": None,
        "denominator_queries": 1,
    }
    assert per_query["q2"]["recall_at_k"]["2"]["value"] is None
    assert per_query["q2"]["ndcg_at_k"]["2"]["value"] is None
    assert per_query["q2"]["judgment_coverage_at_k"]["2"]["value"] is None
    assert report["metrics"]["mean_reciprocal_rank"]["sum_per_query"] == sum(row["mean_reciprocal_rank"]["value"] for row in per_query.values())
    assert report["metrics"]["precision_at_k"]["2"]["value"] == sum(row["precision_at_k"]["2"]["value"] for row in per_query.values()) / 2
    assert report["metrics"]["recall_at_k"]["2"]["sum_per_query"] == sum(
        row["recall_at_k"]["2"]["value"]
        for row in per_query.values()
        if row["recall_at_k"]["2"]["value"] is not None
    )
    assert report["metrics"]["ndcg_at_k"]["2"]["sum_per_query"] == sum(
        row["ndcg_at_k"]["2"]["value"]
        for row in per_query.values()
        if row["ndcg_at_k"]["2"]["value"] is not None
    )
    assert report["metrics"]["judgment_coverage_at_k"]["2"] == {
        "value": 0.5,
        "judged_result_count": sum(
            row["judgment_coverage_at_k"]["2"]["judged_result_count"]
            for row in per_query.values()
        ),
        "returned_result_count": sum(
            row["judgment_coverage_at_k"]["2"]["returned_result_count"]
            for row in per_query.values()
        ),
    }
    assert aggregate["evaluation_id"] != report["evaluation_id"]
    assert report["configuration"]["per_query_metrics"] is True


def test_judgment_coverage_exposes_unjudged_returned_works(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    rows = [json.loads(line) for line in rankings.read_text().splitlines()]
    rows[1]["work_ids"] = ["work-a", "unjudged-work"]
    _jsonl(rankings, rows)

    report = evaluate_semantic_retrieval(
        rankings, judgments, tmp_path / "report.json", ks=[2]
    )

    assert report["metrics"]["judgment_coverage_at_k"]["2"] == {
        "value": round(2 / 3, 12),
        "judged_result_count": 2,
        "returned_result_count": 3,
    }


def test_empty_rankings_have_unknown_judgment_coverage(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    rows = [json.loads(line) for line in rankings.read_text().splitlines()]
    rows[1]["work_ids"] = []
    rows[2]["work_ids"] = []
    _jsonl(rankings, rows)

    report = evaluate_semantic_retrieval(
        rankings, judgments, tmp_path / "report.json", ks=[1]
    )

    assert report["metrics"]["judgment_coverage_at_k"]["1"] == {
        "value": None,
        "judged_result_count": 0,
        "returned_result_count": 0,
    }


def test_semantic_report_audits_exact_query_and_result_overlap(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    run_rows = [json.loads(line) for line in rankings.read_text().splitlines()]
    run_rows[1]["query_work_id"] = "training-query-work"
    _jsonl(rankings, run_rows)
    training = _training_inventory(
        tmp_path / "training.jsonl", ["training-query-work", "work-a"]
    )

    report = evaluate_semantic_retrieval(
        rankings,
        judgments,
        tmp_path / "report.json",
        ks=[1],
        training_file=training,
    )

    overlap = report["training_overlap"]
    assert overlap["status"] == "assessed"
    assert overlap["training_work_count"] == 2
    assert overlap["training_inventory_sha256"]
    assert overlap["query_work_overlap"]["overlap_count"] == 1
    assert overlap["query_work_overlap"]["missing_identifier_count"] == 1
    assert overlap["returned_work_overlap"]["overlap_count"] == 1
    assert overlap["returned_work_overlap"]["overlap_sample"] == ["work-a"]


def test_training_inventory_changes_evaluation_id(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    first_inventory = _training_inventory(
        tmp_path / "training-first.jsonl", ["training-work-a"]
    )
    second_inventory = _training_inventory(
        tmp_path / "training-second.jsonl", ["training-work-b"]
    )
    first = evaluate_semantic_retrieval(
        rankings,
        judgments,
        tmp_path / "first.json",
        ks=[1],
        training_file=first_inventory,
    )
    second = evaluate_semantic_retrieval(
        rankings,
        judgments,
        tmp_path / "second.json",
        ks=[1],
        training_file=second_inventory,
    )

    assert first["evaluation_id"] != second["evaluation_id"]


def test_no_positive_judgments_have_unknown_recall_and_ndcg(tmp_path):
    judgments_rows = [
        {"record_type": "query_judgments", "query_id": "q1", "judgments": [{"work_id": "work-a", "relevance": 0}]},
        {"record_type": "query_judgments", "query_id": "q2", "judgments": [{"work_id": "work-c", "relevance": 0}]},
    ]
    rankings, labels = _inputs(tmp_path, judgments=judgments_rows)
    report = evaluate_semantic_retrieval(rankings, labels, tmp_path / "report.json", ks=[1])
    assert report["metrics"]["recall_at_k"]["1"]["value"] is None
    assert report["metrics"]["recall_at_k"]["1"]["denominator_queries"] == 0
    assert report["metrics"]["ndcg_at_k"]["1"]["value"] is None
    assert report["metrics"]["mean_reciprocal_rank"]["value"] == 0


@pytest.mark.parametrize(
    "options,match",
    [
        ({"run_release": "a", "judgment_release": "b"}, "same dataset_release_id"),
        ({"judgments": [{"record_type": "query_judgments", "query_id": "q1", "judgments": [{"work_id": "work-a", "relevance": 4}]}, {"record_type": "query_judgments", "query_id": "q2", "judgments": []}]}, "integer from 0 through 3"),
    ],
)
def test_invalid_or_mismatched_inputs_are_rejected(tmp_path, options, match):
    rankings, judgments = _inputs(tmp_path, **options)
    with pytest.raises(ValueError, match=match):
        evaluate_semantic_retrieval(rankings, judgments, tmp_path / "report.json")


def test_cli_writes_report_and_does_not_overwrite(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    output = tmp_path / "report.json"
    training = _training_inventory(tmp_path / "training.jsonl", ["work-a"])
    runner = CliRunner()
    result = runner.invoke(
        app,
        ["evaluate-semantic-retrieval", "--rankings", str(rankings), "--judgments", str(judgments), "--training-works", str(training), "--output", str(output), "--ks", "1,3", "--include-per-query"],
    )
    assert result.exit_code == 0, result.output
    assert "queries: 2" in result.output
    assert "per_query" in json.loads(output.read_text())["metrics"]
    rerun = runner.invoke(
        app,
        ["evaluate-semantic-retrieval", "--rankings", str(rankings), "--judgments", str(judgments), "--output", str(output)],
    )
    assert rerun.exit_code == 1
    assert "already exists" in rerun.output


@pytest.mark.parametrize(
    "kind", ["duplicate-query", "duplicate-ranking-work", "duplicate-judgment-work", "missing-query"]
)
def test_duplicate_and_missing_query_inputs_are_rejected(tmp_path, kind):
    rankings, judgments = _inputs(tmp_path)
    rows = [json.loads(line) for line in rankings.read_text().splitlines()]
    labels = [json.loads(line) for line in judgments.read_text().splitlines()]
    if kind == "duplicate-query":
        labels.append(labels[-1])
        expected = "Duplicate query_id"
    elif kind == "duplicate-ranking-work":
        rows[1]["work_ids"] = ["work-a", "work-a"]
        expected = "duplicate work IDs"
    elif kind == "duplicate-judgment-work":
        labels[1]["judgments"].append({"work_id": "work-a", "relevance": 2})
        expected = "repeats work ID"
    else:
        labels.pop()
        expected = "Query IDs must match"
    if kind == "duplicate-ranking-work":
        _jsonl(rankings, rows)
    else:
        _jsonl(judgments, labels)
    with pytest.raises(ValueError, match=expected):
        evaluate_semantic_retrieval(rankings, judgments, tmp_path / "report.json")


def test_evaluation_id_is_stable_for_identical_inputs(tmp_path):
    rankings, judgments = _inputs(tmp_path)
    first = evaluate_semantic_retrieval(rankings, judgments, tmp_path / "first.json", ks=[1, 3])
    second = evaluate_semantic_retrieval(rankings, judgments, tmp_path / "second.json", ks=[1, 3])
    assert first["evaluation_id"] == second["evaluation_id"]
