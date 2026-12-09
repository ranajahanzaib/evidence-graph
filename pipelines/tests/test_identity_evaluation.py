from __future__ import annotations

import hashlib
import json

import pytest
from evidencegraph_pipeline.cli import app
from evidencegraph_pipeline.identity_evaluation import evaluate_identity_resolution
from typer.testing import CliRunner


def _write_jsonl(path, rows):
    data = "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows).encode()
    path.write_bytes(data)
    return data


def _resolution(path, *, groups=None, candidates=None, unresolved=None):
    path.mkdir()
    rows = {
        "identity-links.jsonl": [
            {"left": "provider::a", "right": "provider::b", "match_method": "exact_identifier"}
        ],
        "identity-candidates.jsonl": candidates
        if candidates is not None
        else [{"left": "provider::x", "right": "provider::y", "match_method": "review"}],
        "unresolved-records.jsonl": unresolved
        if unresolved is not None
        else [{"record_ref": f"provider::{ref}"} for ref in ("x", "y", "z", "w")],
        "identity-groups.jsonl": groups
        if groups is not None
        else [{"identity_group": "group-1", "members": ["provider::a", "provider::b", "provider::c"]}],
    }
    artifacts = {}
    for name, values in rows.items():
        content = _write_jsonl(path / name, values)
        artifacts[name] = {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
    (path / "manifest.json").write_text(
        json.dumps(
            {
                "complete": True,
                "inputs": [{"dataset_release_id": "release-a"}],
                "artifacts": artifacts,
            },
            sort_keys=True,
        )
    )
    return path


def _labels(path, pairs, *, release_ids=None):
    rows = [
        {
            "record_type": "manifest",
            "schema_version": 1,
            "dataset_id": "review-set-test-only",
            "source_release_ids": release_ids or ["release-a"],
            "retrieved_at": "2026-01-01T00:00:00Z",
            "license": "test fixture; no research data",
            "review_method": "unit-test fixture",
        }
    ]
    for left, right, same_work in pairs:
        rows.append(
            {
                "record_type": "pair_label",
                "left_record_ref": f"provider::{left}",
                "right_record_ref": f"provider::{right}",
                "same_work": same_work,
                "reviewer": "test-reviewer",
                "reviewed_at": "2026-01-02T00:00:00Z",
                "evidence": "test-only fixture label",
            }
        )
    _write_jsonl(path, rows)
    return path


def test_evaluation_reports_pair_metrics_provenance_and_unresolved_rates(tmp_path) -> None:
    resolution = _resolution(tmp_path / "resolution")
    labels = _labels(
        tmp_path / "labels.jsonl",
        [("a", "b", True), ("a", "c", False), ("x", "y", True), ("z", "w", False)],
    )
    output = tmp_path / "report.json"

    report = evaluate_identity_resolution(resolution, labels, output)

    assert report["schema_version"] == 1
    assert len(report["evaluation_id"]) == 64
    assert len(report["label_file_sha256"]) == 64
    assert len(report["resolver_manifest_sha256"]) == 64
    assert report["dataset"]["source_release_ids"] == ["release-a"]
    assert report["metrics"] == {
        "pair_count": 4,
        "confusion_matrix": {
            "true_positive": 1,
            "false_positive": 1,
            "false_negative": 1,
            "true_negative": 1,
        },
        "precision": {"value": 0.5, "numerator": 1, "denominator": 2},
        "recall": {"value": 0.5, "numerator": 1, "denominator": 2},
        "f1": {"value": 0.5, "numerator": 2, "denominator": 4},
        "unresolved_record_count": 4,
        "labeled_record_count": 7,
        "unresolved_rate": {"value": 4 / 7, "numerator": 4, "denominator": 7},
        "candidate_record_count": 2,
        "explicitly_unresolved_record_count": 4,
    }
    assert json.loads(output.read_text()) == report


def test_empty_positive_denominators_are_reported_as_unknown(tmp_path) -> None:
    resolution = _resolution(
        tmp_path / "resolution",
        groups=[
            {"identity_group": "group-a", "members": ["provider::a", "provider::b"]},
            {"identity_group": "group-c", "members": ["provider::c", "provider::d"]},
        ],
        candidates=[],
        unresolved=[],
    )
    labels = _labels(tmp_path / "labels.jsonl", [("a", "c", False)])

    report = evaluate_identity_resolution(resolution, labels, tmp_path / "report.json")

    assert report["metrics"]["precision"] == {"value": None, "numerator": 0, "denominator": 0}
    assert report["metrics"]["recall"] == {"value": None, "numerator": 0, "denominator": 0}
    assert report["metrics"]["f1"] == {"value": None, "numerator": 0, "denominator": 0}


def test_unknown_record_references_are_rejected(tmp_path) -> None:
    resolution = _resolution(tmp_path / "resolution")
    labels = _labels(tmp_path / "labels.jsonl", [("missing", "a", True)])

    with pytest.raises(ValueError, match="unknown resolver records"):
        evaluate_identity_resolution(resolution, labels, tmp_path / "report.json")


def test_label_source_releases_must_be_part_of_resolver_inputs(tmp_path) -> None:
    resolution = _resolution(tmp_path / "resolution")
    labels = _labels(
        tmp_path / "labels.jsonl", [("a", "b", True)], release_ids=["other-release"]
    )

    with pytest.raises(ValueError, match="not present in the resolver inputs"):
        evaluate_identity_resolution(resolution, labels, tmp_path / "report.json")


@pytest.mark.parametrize("pairs, message", [
    ([("a", "b", True), ("b", "a", True)], "duplicate pair label"),
    ([("a", "b", True), ("a", "b", False)], "conflicting pair label"),
])
def test_duplicate_and_conflicting_pairs_are_rejected(tmp_path, pairs, message) -> None:
    resolution = _resolution(tmp_path / "resolution")
    labels = _labels(tmp_path / "labels.jsonl", pairs)

    with pytest.raises(ValueError, match=message):
        evaluate_identity_resolution(resolution, labels, tmp_path / "report.json")


def test_cli_writes_a_report_and_preserves_immutable_output(tmp_path) -> None:
    resolution = _resolution(tmp_path / "resolution")
    labels = _labels(tmp_path / "labels.jsonl", [("a", "b", True)])
    output = tmp_path / "report.json"

    result = CliRunner().invoke(
        app,
        [
            "evaluate-identities",
            "--resolution",
            str(resolution),
            "--labels",
            str(labels),
            "--output",
            str(output),
        ],
    )

    assert result.exit_code == 0, result.output
    assert json.loads(output.read_text())["metrics"]["pair_count"] == 1
    with pytest.raises(FileExistsError, match="already exists"):
        evaluate_identity_resolution(resolution, labels, output)


def test_tampered_resolver_artifact_is_rejected(tmp_path) -> None:
    resolution = _resolution(tmp_path / "resolution")
    with (resolution / "identity-groups.jsonl").open("a") as stream:
        stream.write("{}\n")
    labels = _labels(tmp_path / "labels.jsonl", [("a", "b", True)])

    with pytest.raises(ValueError, match="does not match its manifest digest"):
        evaluate_identity_resolution(resolution, labels, tmp_path / "report.json")
