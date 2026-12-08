from evidencegraph_pipeline.publishing import _track_semanticscholar_relationship


def empty_report():
    return {
        "duplicate_references_in_source": 0,
        "self_references_skipped": 0,
        "chronology_anomalies_preserved": 0,
        "chronology_anomaly_examples": [],
    }


def test_semanticscholar_release_metrics_keep_duplicates_self_edges_and_dates_distinct():
    report = empty_report()
    seen_edges = set()
    years = {"newer": 2018, "older": 2020, "unknown": None}

    assert _track_semanticscholar_relationship(
        report, seen_edges, "newer", "older", years
    )
    assert _track_semanticscholar_relationship(
        report, seen_edges, "newer", "older", years
    )
    assert not _track_semanticscholar_relationship(
        report, seen_edges, "newer", "newer", years
    )
    assert _track_semanticscholar_relationship(
        report, seen_edges, "unknown", "older", years
    )

    assert report["duplicate_references_in_source"] == 1
    assert report["self_references_skipped"] == 1
    assert report["chronology_anomalies_preserved"] == 1
    assert report["chronology_anomaly_examples"] == [
        {
            "citing_work_id": "newer",
            "citing_year": 2018,
            "cited_work_id": "older",
            "cited_year": 2020,
        }
    ]
