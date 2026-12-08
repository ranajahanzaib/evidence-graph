from evidencegraph_pipeline.normalization import (
    OpenAlexWork,
    canonical_work_id,
    normalize_doi,
    normalize_work,
    recover_abstract,
)


def test_normalizes_doi_url_and_prefix() -> None:
    assert normalize_doi("https://doi.org/10.1234/ABC.5") == "10.1234/abc.5"
    assert normalize_doi("doi: 10.1234/ABC.5") == "10.1234/abc.5"
    assert normalize_doi(None) is None


def test_recovers_inverted_abstract_index_in_word_order() -> None:
    assert (
        recover_abstract({"network": [2], "A": [0], "citation": [1]})
        == "A citation network"
    )
    assert recover_abstract(None) is None


def test_internal_work_id_is_deterministic_and_source_scoped() -> None:
    source_id = "https://openalex.org/W123"
    assert canonical_work_id(source_id) == canonical_work_id(source_id)
    assert canonical_work_id(source_id).startswith("egw_")
    assert canonical_work_id(source_id) != canonical_work_id(
        "https://other.example/W123"
    )


def test_normalization_preserves_provider_reference_ids_without_claiming_resolution() -> (
    None
):
    work = OpenAlexWork.model_validate(
        {
            "id": "https://openalex.org/W123",
            "doi": "https://doi.org/10.1234/ABC",
            "title": "Evidence networks",
            "referenced_works": ["https://openalex.org/W456"],
            "authorships": [{"author": {"display_name": "A. Researcher"}}],
            "abstract_inverted_index": {"Evidence": [0], "networks": [1]},
        }
    )

    normalized = normalize_work(work)
    assert normalized["identifiers"]["doi"] == "10.1234/abc"
    assert normalized["authors"] == ["A. Researcher"]
    assert normalized["referenced_source_ids"] == ["https://openalex.org/W456"]
    assert normalized["identity_resolution"] == "source_record_only"


def test_normalization_retains_openalex_external_identifiers() -> None:
    work = OpenAlexWork.model_validate(
        {
            "id": "https://openalex.org/W123",
            "title": "Evidence networks",
            "ids": {
                "pmid": "https://pubmed.ncbi.nlm.nih.gov/12345",
                "pmcid": "https://pmc.ncbi.nlm.nih.gov/articles/PMC987654/",
                "arxiv": "2301.01234v2",
            },
        }
    )

    normalized = normalize_work(work)
    assert normalized["identifiers"]["pmid"] == "12345"
    assert normalized["identifiers"]["pmc"] == "PMC987654"
    assert normalized["identifiers"]["arxiv"] == "2301.01234v2"


def test_missing_title_is_rejected_for_quarantine() -> None:
    try:
        OpenAlexWork.model_validate({"id": "https://openalex.org/W123", "title": "  "})
    except ValueError as error:
        assert "usable title" in str(error)
    else:
        raise AssertionError("A title-less record must be rejected")
