"""Synthetic structural fixtures; these are not research records."""

import json

from evidencegraph_pipeline.semanticscholar import (
    import_semanticscholar_jsonl,
    normalize_paper,
)


def test_normalize_paper_keeps_source_id_and_field_availability():
    record = normalize_paper(
        {
            "paperId": "fixture-id",
            "title": "Fixture title",
            "externalIds": {"DOI": "10.0000/fixture"},
            "authors": [{"name": "Example Author"}],
            "year": None,
        },
        "2026-01-01T00:00:00+00:00",
    )
    assert record["source_id"] == "S2:fixture-id"
    assert record["field_availability"]["title"] is True
    assert record["field_availability"]["abstract"] is False
    assert record["identifiers"]["doi"] == "10.0000/fixture"


def test_bulk_import_normalizes_relationship_observations(tmp_path):
    source = tmp_path / "fixture.jsonl"
    source.write_text(
        json.dumps(
            {
                "paperId": "fixture-id",
                "title": "Fixture",
                "references": [
                    {
                        "paper": {"paperId": "target-id", "title": "Target"},
                        "contexts": ["fixture context"],
                        "intents": ["background"],
                        "isInfluential": False,
                    }
                ],
            }
        )
        + "\n"
    )
    output = tmp_path / "output"
    manifest = import_semanticscholar_jsonl(
        source, output, source_release="fixture-release"
    )
    relation = json.loads((output / "relationships.jsonl").read_text().splitlines()[0])
    assert manifest["records_normalized"] == 1
    assert manifest["citation_contexts_display_permitted"] is False
    assert relation["direction"] == "references"
    assert relation["contexts"] == ["fixture context"]
    assert relation["intents"] == ["background"]


def test_bulk_citation_rows_keep_provider_observations(tmp_path):
    source = tmp_path / "citation-fixture.jsonl"
    source.write_text(
        json.dumps(
            {
                "citingPaperId": "citing-id",
                "citedPaperId": "cited-id",
                "contexts": ["fixture context"],
                "intents": ["method"],
                "isInfluential": True,
            }
        )
        + "\n"
    )
    output = tmp_path / "citation-output"
    manifest = import_semanticscholar_jsonl(
        source,
        output,
        source_release="fixture-release",
        dataset_kind="citations",
        display_contexts=True,
    )
    relation = json.loads((output / "relationships.jsonl").read_text().splitlines()[0])
    assert manifest["records_received"] == 1
    assert manifest["citation_contexts_display_permitted"] is True
    assert relation["paper_id"] == "citing-id"
    assert relation["related_paper_id"] == "cited-id"
    assert relation["is_influential"] is True
