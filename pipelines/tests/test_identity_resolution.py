from __future__ import annotations

import json

from evidencegraph_pipeline.identity_resolution import resolve_identity_releases


def _release(path, *, source, release_id, filename, rows):
    path.mkdir()
    (path / "manifest.json").write_text(
        json.dumps(
            {
                "source": source,
                "dataset_release_id": release_id,
                "complete": True,
                "normalized_pages": [{"path": filename}],
            }
        )
    )
    (path / filename).write_text("".join(json.dumps(row) + "\n" for row in rows))


def _openalex(
    work_id, doi, *, title="A scientific title", year=2024, authors=None, arxiv=None
):
    identifiers = {"openalex": f"https://openalex.org/{work_id}", "doi": doi}
    if arxiv:
        identifiers["arxiv"] = arxiv
    return {
        "source": "OpenAlex",
        "source_id": f"https://openalex.org/{work_id}",
        "id": f"egw_{work_id.lower()}",
        "identifiers": identifiers,
        "title": title,
        "publication_year": year,
        "authors": authors or ["Alex Researcher"],
    }


def _semantic(
    paper_id, doi, *, title="A scientific title", year=2024, authors=None, arxiv=None
):
    identifiers = {"semantic_scholar": f"S2:{paper_id}", "doi": doi}
    if arxiv:
        identifiers["arxiv"] = arxiv
    return {
        "source": "Semantic Scholar",
        "source_id": f"S2:{paper_id}",
        "id": f"egw_s2_{paper_id}",
        "identifiers": identifiers,
        "title": title,
        "publication_year": year,
        "authors": authors or ["Alex Researcher"],
    }


def _read_jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_exact_shared_doi_links_records_deterministically(tmp_path) -> None:
    openalex = tmp_path / "openalex"
    semantic = tmp_path / "semantic"
    _release(
        openalex,
        source="OpenAlex",
        release_id="openalex-r1",
        filename="normalized-000001.jsonl",
        rows=[_openalex("W1", "10.1234/ABC")],
    )
    _release(
        semantic,
        source="Semantic Scholar Academic Graph API",
        release_id="s2-r1",
        filename="normalized-papers.jsonl",
        rows=[_semantic("paper-1", "10.1234/abc")],
    )
    output = tmp_path / "identities"

    report = resolve_identity_releases([openalex, semantic], output)
    links = _read_jsonl(output / "identity-links.jsonl")
    groups = _read_jsonl(output / "identity-groups.jsonl")

    assert len(links) == 1
    assert links[0]["match_method"] == "exact_identifier"
    assert links[0]["match_confidence"] == 1.0
    assert links[0]["identifier_precedence"][0] == "doi"
    assert len(groups) == 1 and len(groups[0]["members"]) == 2
    assert report["quality_report"]["ground_truth_available"] is False


def test_conflicting_preprint_ids_remain_review_candidates(tmp_path) -> None:
    openalex = tmp_path / "openalex"
    semantic = tmp_path / "semantic"
    _release(
        openalex,
        source="OpenAlex",
        release_id="openalex-r1",
        filename="normalized-000001.jsonl",
        rows=[_openalex("W1", "10.1234/shared", arxiv="2301.00001v1")],
    )
    _release(
        semantic,
        source="Semantic Scholar Academic Graph API",
        release_id="s2-r1",
        filename="normalized-papers.jsonl",
        rows=[_semantic("paper-1", "10.1234/shared", arxiv="2301.00002v2")],
    )
    output = tmp_path / "identities"

    report = resolve_identity_releases([openalex, semantic], output)
    candidates = _read_jsonl(output / "identity-candidates.jsonl")

    assert report["quality_report"]["exact_resolved_pair_links"] == 0
    assert candidates[0]["match_method"] == "exact_identifier_conflict"
    assert candidates[0]["conflicting_identifiers"][0]["identifier_type"] == "arxiv"
    assert not (output / "identity-groups.jsonl").read_text().strip()


def test_transitive_identifier_links_do_not_join_conflicting_group_members(
    tmp_path,
) -> None:
    first = _openalex("W1", "10.1234/shared", arxiv="2301.00001")
    bridge = _semantic("paper-1", "10.1234/shared")
    bridge["identifiers"].update({"pmid": "12345"})
    last = {
        "source": "Crossref",
        "source_id": "crossref-record-1",
        "id": "egw_crossref",
        "identifiers": {"pmid": "12345", "arxiv": "2301.00002"},
        "title": "A scientific title",
        "publication_year": 2024,
        "authors": ["Alex Researcher"],
    }
    openalex = tmp_path / "openalex"
    semantic = tmp_path / "semantic"
    crossref = tmp_path / "crossref"
    _release(
        openalex,
        source="OpenAlex",
        release_id="openalex-r1",
        filename="normalized-000001.jsonl",
        rows=[first],
    )
    _release(
        semantic,
        source="Semantic Scholar Academic Graph API",
        release_id="s2-r1",
        filename="normalized-papers.jsonl",
        rows=[bridge],
    )
    _release(
        crossref,
        source="Crossref",
        release_id="crossref-r1",
        filename="normalized-papers.jsonl",
        rows=[last],
    )
    output = tmp_path / "identities"

    resolve_identity_releases([openalex, semantic, crossref], output)
    links = _read_jsonl(output / "identity-links.jsonl")
    candidates = _read_jsonl(output / "identity-candidates.jsonl")
    groups = _read_jsonl(output / "identity-groups.jsonl")

    assert len(links) == 1
    conflict = next(
        row for row in candidates if row["match_method"] == "exact_identifier_conflict"
    )
    assert conflict["conflicting_identifiers"][0]["identifier_type"] == "arxiv"
    assert len(groups) == 1 and len(groups[0]["members"]) == 2


def test_fuzzy_title_needs_author_and_year_evidence_and_never_merges(tmp_path) -> None:
    openalex = tmp_path / "openalex"
    semantic = tmp_path / "semantic"
    _release(
        openalex,
        source="OpenAlex",
        release_id="openalex-r1",
        filename="normalized-000001.jsonl",
        rows=[_openalex("W1", None, title="A comprehensive study of scholarly graphs")],
    )
    _release(
        semantic,
        source="Semantic Scholar Academic Graph API",
        release_id="s2-r1",
        filename="normalized-papers.jsonl",
        rows=[
            _semantic(
                "paper-1", None, title="A comprehensive study on scholarly graphs"
            )
        ],
    )
    output = tmp_path / "identities"

    report = resolve_identity_releases([openalex, semantic], output)
    candidate = _read_jsonl(output / "identity-candidates.jsonl")[0]
    assert candidate["match_method"] == "fuzzy_title_with_author_and_year_evidence"
    assert candidate["score_is_probability"] is False
    assert report["quality_report"]["exact_resolved_pair_links"] == 0
    assert not (output / "identity-groups.jsonl").read_text().strip()


def test_similar_titles_without_a_shared_full_author_remain_unresolved(
    tmp_path,
) -> None:
    openalex = tmp_path / "openalex"
    semantic = tmp_path / "semantic"
    _release(
        openalex,
        source="OpenAlex",
        release_id="openalex-r1",
        filename="normalized-000001.jsonl",
        rows=[
            _openalex(
                "W1",
                None,
                title="A comprehensive study of scholarly graphs",
                authors=["Alex Researcher"],
            )
        ],
    )
    _release(
        semantic,
        source="Semantic Scholar Academic Graph API",
        release_id="s2-r1",
        filename="normalized-papers.jsonl",
        rows=[
            _semantic(
                "paper-1",
                None,
                title="A comprehensive study on scholarly graphs",
                authors=["Other Researcher"],
            )
        ],
    )
    output = tmp_path / "identities"

    report = resolve_identity_releases([openalex, semantic], output)
    assert not (output / "identity-candidates.jsonl").read_text().strip()
    assert report["quality_report"]["unresolved_records"] == 2


def test_records_without_identifiers_are_counted_as_unresolved(tmp_path) -> None:
    release = tmp_path / "provider"
    _release(
        release,
        source="Provider",
        release_id="provider-r1",
        filename="normalized-papers.jsonl",
        rows=[
            {
                "source": "Provider",
                "source_id": "record-1",
                "id": "egw_record_1",
                "identifiers": {},
                "title": "A work with no external identifier",
                "publication_year": None,
                "authors": [],
            }
        ],
    )
    output = tmp_path / "identities"

    report = resolve_identity_releases([release], output)

    assert report["quality_report"]["source_records"] == 1
    assert report["quality_report"]["unresolved_records"] == 1


def test_pubmed_metadata_observation_maps_doi_pmc_and_pmid(tmp_path) -> None:
    release = tmp_path / "pubmed"
    release.mkdir()
    (release / "manifest.json").write_text(
        json.dumps(
            {
                "source": "pubmed",
                "dataset_release_id": "pm-r1",
                "retrieved_at": "2026-12-08T00:00:00Z",
                "license_note": "Bibliographic metadata observation.",
                "complete": True,
            }
        )
    )
    (release / "observation.json").write_text(
        json.dumps(
            {
                "provider": "pubmed",
                "identifier_type": "pmid",
                "identifier": "12345",
                "source_record_id": "12345",
                "fields": {
                    "title": "A biomedical work",
                    "doi": "10.1234/BIOMED",
                    "pmc": "PMC987654",
                    "articleids": [{"idtype": "arxiv", "value": "2301.01234"}],
                },
                "status": "found",
            }
        )
    )
    output = tmp_path / "identities"

    report = resolve_identity_releases([release], output)
    unresolved = _read_jsonl(output / "unresolved-records.jsonl")[0]
    input_provenance = report["inputs"][0]

    assert unresolved["identifiers"] == {
        "arxiv": ["2301.01234"],
        "doi": ["10.1234/biomed"],
        "pmcid": ["PMC987654"],
        "pmid": ["12345"],
    }
    assert report["quality_report"]["identifier_observations_by_type"]["pmcid"] == 1
    assert input_provenance["retrieved_at"] == "2026-12-08T00:00:00Z"
    assert input_provenance["license_note"] == "Bibliographic metadata observation."
    assert input_provenance["manifest_sha256"]
