from __future__ import annotations

import asyncio

import httpx
import pytest

from evidencegraph_pipeline.metadata_adapters import (
    lookup_metadata,
    normalize_provider_record,
    validate_identifier,
    write_observation,
)


@pytest.mark.parametrize(
    ("provider", "identifier", "payload", "expected_id", "expected_field"),
    [
        (
            "crossref",
            "10.5555/example",
            {
                "message": {
                    "DOI": "10.5555/example",
                    "title": ["A title"],
                    "published": {"date-parts": [[2024]]},
                }
            },
            "10.5555/example",
            ("title", ["A title"]),
        ),
        (
            "datacite",
            "10.5555/example",
            {
                "data": {
                    "id": "10.5555/example",
                    "attributes": {
                        "titles": [{"title": "A dataset"}],
                        "rightsList": [{"rights": "CC0"}],
                    },
                }
            },
            "10.5555/example",
            ("rights", [{"rights": "CC0"}]),
        ),
        (
            "pubmed",
            "12345",
            {
                "result": {
                    "12345": {
                        "uid": "12345",
                        "title": "A biomedical paper",
                        "authors": [],
                    }
                }
            },
            "12345",
            ("title", "A biomedical paper"),
        ),
        (
            "orcid",
            "0000-0002-1825-0097",
            {
                "orcid-identifier": {"path": "0000-0002-1825-0097"},
                "person": {"name": {"given-names": {"value": "Ada"}}},
            },
            "0000-0002-1825-0097",
            ("given_names", "Ada"),
        ),
        (
            "ror",
            "01ggx4157",
            {
                "id": "https://ror.org/01ggx4157",
                "names": [{"value": "Example University"}],
                "status": "active",
            },
            "https://ror.org/01ggx4157",
            ("status", "active"),
        ),
        (
            "unpaywall",
            "10.5555/example",
            {"doi": "10.5555/example", "is_oa": True, "oa_status": "green"},
            "10.5555/example",
            ("is_oa", True),
        ),
    ],
)
def test_provider_normalizers_keep_identity_provenance_and_distinct_fields(
    provider, identifier, payload, expected_id, expected_field
) -> None:
    observation = normalize_provider_record(
        provider, identifier, payload, "2026-12-08T00:00:00+00:00"
    )
    assert observation.provider == provider
    assert observation.source_record_id == expected_id
    assert observation.retrieved_at == "2026-12-08T00:00:00+00:00"
    assert observation.status == "found"
    assert observation.license_note
    assert observation.fields[expected_field[0]] == expected_field[1]
    assert observation.field_availability[expected_field[0]] is True


@pytest.mark.parametrize(
    ("provider", "identifier", "expected"),
    [
        ("crossref", "https://doi.org/10.1234/ABC", ("doi", "10.1234/abc")),
        ("pubmed", "PMID: 12345", ("pmid", "12345")),
        (
            "orcid",
            "https://orcid.org/0000-0002-1825-0097",
            ("orcid", "0000-0002-1825-0097"),
        ),
        ("ror", "https://ror.org/01ggx4157", ("ror", "01ggx4157")),
    ],
)
def test_identifiers_are_normalized_per_provider(
    provider, identifier, expected
) -> None:
    assert validate_identifier(provider, identifier) == expected


@pytest.mark.parametrize(
    ("status_code", "expected_status"), [(503, "error"), (404, "not_found")]
)
def test_provider_failures_are_captured_without_erasing_source_context(
    monkeypatch, status_code, expected_status
) -> None:
    request = httpx.Request("GET", "https://example.invalid")
    response = httpx.Response(status_code, request=request)
    failure = httpx.HTTPStatusError(
        "service unavailable", request=request, response=response
    )

    async def fail(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr("evidencegraph_pipeline.metadata_adapters._fetch", fail)
    observation = asyncio.run(
        lookup_metadata("crossref", "10.1234/example", request_delay=0)
    )
    assert observation.status == expected_status
    assert observation.identifier == "10.1234/example"
    assert observation.fields == {}
    assert observation.field_availability == {}
    assert f"HTTP {status_code}" in (observation.error or "")


def test_observation_manifest_keeps_source_lineage_and_checksum(tmp_path) -> None:
    observation = normalize_provider_record(
        "crossref",
        "10.5555/example",
        {"message": {"DOI": "10.5555/example", "title": ["A title"]}},
        "2026-12-08T00:00:00+00:00",
    )
    manifest = write_observation(tmp_path / "release", observation)
    assert manifest["source"] == "crossref"
    assert manifest["identifier"] == "10.5555/example"
    assert manifest["source_record_id"] == "10.5555/example"
    assert manifest["source_url"].endswith("/10.5555%2Fexample")
    assert manifest["artifact"]["sha256"]
    assert manifest["complete"] is True


@pytest.mark.parametrize(
    ("provider", "identifier", "environment", "expected_delay", "payload"),
    [
        (
            "pubmed",
            "12345",
            {},
            0.34,
            {"result": {"12345": {"uid": "12345", "title": "A record"}}},
        ),
        (
            "pubmed",
            "12345",
            {"NCBI_API_KEY": "test-key"},
            0.1,
            {"result": {"12345": {"uid": "12345", "title": "A record"}}},
        ),
        (
            "unpaywall",
            "10.1234/example",
            {"UNPAYWALL_EMAIL": "reader@example.org"},
            0.9,
            {"doi": "10.1234/example", "is_oa": True},
        ),
    ],
)
def test_provider_pacing_respects_published_request_limits(
    monkeypatch, provider, identifier, environment, expected_delay, payload
) -> None:
    for key in ("NCBI_API_KEY", "UNPAYWALL_EMAIL"):
        monkeypatch.delenv(key, raising=False)
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    seen: list[float] = []

    async def fake_fetch(_provider, _kind, _identifier, _client, delay):
        seen.append(delay)
        return payload

    monkeypatch.setattr("evidencegraph_pipeline.metadata_adapters._fetch", fake_fetch)
    observation = asyncio.run(lookup_metadata(provider, identifier, request_delay=0))
    assert observation.status == "found"
    assert seen == [expected_delay]
