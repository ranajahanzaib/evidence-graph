from __future__ import annotations

import json

import pytest
from evidencegraph_pipeline.training_overlap import assess_training_overlap


def _inventory(path, work_ids):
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
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    return path


def test_reports_query_and_returned_work_overlaps(tmp_path):
    training_file = _inventory(tmp_path / "training.jsonl", ["work-a", "work-q"])
    report = assess_training_overlap(
        training_file,
        ["work-q", "work-r"],
        {"q1": ["work-a", "work-b"], "q2": ["work-a"]},
    )

    assert report["status"] == "assessed"
    assert report["training_work_count"] == 2
    assert report["training_inventory_sha256"]
    assert report["query_work_overlap"] == {
        "status": "assessed",
        "identifier_count": 2,
        "missing_identifier_count": 0,
        "overlap_count": 1,
        "overlap_sample": ["work-q"],
        "sample_limit": 100,
    }
    assert report["returned_work_overlap"]["identifier_count"] == 3
    assert report["returned_work_overlap"]["overlap_count"] == 2
    assert report["returned_work_overlap"]["overlap_sample"] == ["work-a"]


def test_reports_zero_exact_overlap_as_assessed(tmp_path):
    training_file = _inventory(tmp_path / "training.jsonl", ["training-only"])
    report = assess_training_overlap(
        training_file, ["query-work"], {"q1": ["result-work"]}
    )

    assert report["status"] == "assessed"
    assert report["query_work_overlap"]["overlap_count"] == 0
    assert report["returned_work_overlap"]["overlap_count"] == 0


def test_missing_inventory_is_not_reported_as_zero_overlap():
    report = assess_training_overlap(None, [], {"q1": ["result-work"]})

    assert report["status"] == "not_assessed"
    assert report["query_work_overlap"]["overlap_count"] is None
    assert report["returned_work_overlap"]["overlap_count"] is None


def test_semantic_query_without_work_id_is_not_reported_as_zero(tmp_path):
    training_file = _inventory(tmp_path / "training.jsonl", ["training-only"])
    report = assess_training_overlap(training_file, [], {"q1": ["result-work"]})

    assert report["query_work_overlap"]["status"] == "not_assessed"
    assert report["query_work_overlap"]["overlap_count"] is None
    assert report["query_work_overlap"]["missing_identifier_count"] == 1
    assert report["returned_work_overlap"]["overlap_count"] == 0


def test_overlap_sample_is_bounded_and_independent_of_input_order(tmp_path):
    work_ids = [f"work-{index:03}" for index in reversed(range(103))]
    training_file = _inventory(tmp_path / "training.jsonl", work_ids)
    report = assess_training_overlap(training_file, [], {"q1": work_ids})

    assert report["returned_work_overlap"]["overlap_count"] == 103
    assert report["returned_work_overlap"]["sample_limit"] == 100
    assert report["returned_work_overlap"]["overlap_sample"] == [
        f"work-{index:03}" for index in range(100)
    ]


def test_duplicate_training_work_ids_are_rejected(tmp_path):
    training_file = _inventory(tmp_path / "training.jsonl", ["work-a", "work-a"])
    with pytest.raises(ValueError, match="repeats work ID"):
        assess_training_overlap(training_file, [], {})
