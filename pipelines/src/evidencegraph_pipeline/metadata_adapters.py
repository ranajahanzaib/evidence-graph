from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote
from uuid import uuid4

import httpx

from evidencegraph_pipeline.normalization import normalize_doi

PROVIDERS = ("crossref", "datacite", "pubmed", "orcid", "ror", "unpaywall")
DOI_PATTERN = re.compile(r"^10\.\d{4,9}/\S+$", re.IGNORECASE)
ORCID_PATTERN = re.compile(r"^\d{4}-\d{4}-\d{4}-\d{3}[\dX]$", re.IGNORECASE)
ROR_PATTERN = re.compile(
    r"^(?:https://ror\.org/)?0[0-9a-hj-km-np-tv-z]{6}[0-9]{2}$", re.IGNORECASE
)


@dataclass(frozen=True)
class MetadataObservation:
    provider: str
    identifier_type: str
    identifier: str
    source_record_id: str | None
    retrieved_at: str
    status: str
    license_note: str
    fields: dict[str, Any]
    error: str | None = None
    field_availability: dict[str, bool] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.field_availability:
            object.__setattr__(
                self,
                "field_availability",
                {key: value is not None for key, value in self.fields.items()},
            )


def _text_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item.strip() for item in value if isinstance(item, str) and item.strip()]


def _normalize_crossref(
    identifier: str, payload: dict[str, Any], retrieved_at: str
) -> MetadataObservation:
    message = payload.get("message")
    if not isinstance(message, dict):
        raise TypeError("Crossref response has no message object.")
    authors = message.get("author") or []
    return MetadataObservation(
        provider="crossref",
        identifier_type="doi",
        identifier=identifier,
        source_record_id=message.get("DOI") or identifier,
        retrieved_at=retrieved_at,
        status="found",
        license_note="Crossref metadata is openly available; any content license URL below is a provider-deposited observation and does not grant rights to the content.",
        fields={
            "title": _text_list(message.get("title")),
            "subtitle": _text_list(message.get("subtitle")),
            "author": [
                {
                    key: value
                    for key, value in author.items()
                    if key in ("given", "family", "ORCID", "affiliation")
                }
                for author in authors
                if isinstance(author, dict)
            ],
            "publication_year": _date_year(
                message.get("published-print")
                or message.get("published-online")
                or message.get("created")
            ),
            "container_title": _text_list(message.get("container-title")),
            "publisher": message.get("publisher"),
            "type": message.get("type"),
            "license": message.get("license") or [],
            "orcid_ids": [
                author.get("ORCID")
                for author in authors
                if isinstance(author, dict) and author.get("ORCID")
            ],
            "ror_ids": [
                affiliation.get("id")
                for author in authors
                if isinstance(author, dict)
                for affiliation in author.get("affiliation", [])
                if isinstance(affiliation, dict) and affiliation.get("id")
            ],
        },
    )


def _normalize_datacite(
    identifier: str, payload: dict[str, Any], retrieved_at: str
) -> MetadataObservation:
    data = payload.get("data")
    attributes = data.get("attributes") if isinstance(data, dict) else None
    if not isinstance(attributes, dict):
        raise TypeError("DataCite response has no data attributes.")
    titles = attributes.get("titles") or []
    creators = attributes.get("creators") or []
    return MetadataObservation(
        provider="datacite",
        identifier_type="doi",
        identifier=identifier,
        source_record_id=data.get("id") or identifier,
        retrieved_at=retrieved_at,
        status="found",
        license_note="DataCite metadata is CC0; rights statements in a DOI record apply to the described resource and are preserved as provider claims.",
        fields={
            "titles": [item for item in titles if isinstance(item, dict)],
            "creators": [item for item in creators if isinstance(item, dict)],
            "publication_year": attributes.get("publicationYear"),
            "publisher": attributes.get("publisher"),
            "types": attributes.get("types"),
            "rights": attributes.get("rightsList") or [],
            "dates": attributes.get("dates") or [],
            "related_identifiers": attributes.get("relatedIdentifiers") or [],
            "url": attributes.get("url"),
        },
    )


def _normalize_pubmed(
    identifier: str, payload: dict[str, Any], retrieved_at: str
) -> MetadataObservation:
    result = payload.get("result")
    record = result.get(identifier) if isinstance(result, dict) else None
    if not isinstance(record, dict):
        raise TypeError("PubMed response did not contain the requested record.")
    return MetadataObservation(
        provider="pubmed",
        identifier_type="pmid",
        identifier=identifier,
        source_record_id=str(record.get("uid", identifier)),
        retrieved_at=retrieved_at,
        status="found",
        license_note="PubMed bibliographic metadata is an NCBI provider observation. Full-text and abstract rights are not implied by this metadata response.",
        fields={
            key: record.get(key)
            for key in (
                "title",
                "pubdate",
                "epubdate",
                "authors",
                "fulljournalname",
                "journal",
                "volume",
                "issue",
                "pages",
                "elocationid",
                "doi",
                "pmc",
                "articleids",
            )
        },
    )


def _normalize_orcid(
    identifier: str, payload: dict[str, Any], retrieved_at: str
) -> MetadataObservation:
    person = payload.get("person") or {}
    if not isinstance(person, dict):
        raise TypeError("ORCID response person field is not an object.")
    name = person.get("name") or {}
    biography = person.get("biography") or {}
    activities = payload.get("activities-summary") or {}
    employments = (activities.get("employments") or {}).get("employment-summary") or []
    works = (activities.get("works") or {}).get("group") or []
    return MetadataObservation(
        provider="orcid",
        identifier_type="orcid",
        identifier=identifier,
        source_record_id=payload.get("orcid-identifier", {}).get("path", identifier),
        retrieved_at=retrieved_at,
        status="found",
        license_note="Only public ORCID record data is requested. Retain ORCID attribution and comply with the ORCID Public API terms; public visibility does not change rights in linked works.",
        fields={
            "given_names": (name.get("given-names") or {}).get("value"),
            "family_name": (name.get("family-name") or {}).get("value"),
            "credit_name": (name.get("credit-name") or {}).get("value"),
            "biography": (
                biography.get("content") if isinstance(biography, dict) else None
            ),
            "employments": [item for item in employments if isinstance(item, dict)],
            "works": [item for item in works if isinstance(item, dict)],
        },
    )


def _normalize_ror(
    identifier: str, payload: dict[str, Any], retrieved_at: str
) -> MetadataObservation:
    names = payload.get("names") or []
    locations = payload.get("locations") or []
    return MetadataObservation(
        provider="ror",
        identifier_type="ror",
        identifier=identifier,
        source_record_id=payload.get("id") or identifier,
        retrieved_at=retrieved_at,
        status="found",
        license_note="ROR registry identifiers and metadata are CC0.",
        fields={
            "names": [item for item in names if isinstance(item, dict)],
            "types": payload.get("types") or [],
            "status": payload.get("status"),
            "established": payload.get("established"),
            "locations": [item for item in locations if isinstance(item, dict)],
            "links": payload.get("links") or [],
            "domains": payload.get("domains") or [],
            "external_ids": payload.get("external_ids") or [],
            "relationships": payload.get("relationships") or [],
        },
    )


def _normalize_unpaywall(
    identifier: str, payload: dict[str, Any], retrieved_at: str
) -> MetadataObservation:
    return MetadataObservation(
        provider="unpaywall",
        identifier_type="doi",
        identifier=identifier,
        source_record_id=payload.get("doi") or identifier,
        retrieved_at=retrieved_at,
        status="found",
        license_note="Unpaywall is an API metadata observation. A location's license and open-access status apply to that location and do not establish redistribution rights for other copies.",
        fields={
            key: payload.get(key)
            for key in (
                "is_oa",
                "oa_status",
                "has_repository_copy",
                "journal_is_oa",
                "journal_is_in_doaj",
                "best_oa_location",
                "oa_locations",
                "published_date",
                "updated",
                "title",
                "genre",
            )
        },
    )


def _date_year(value: Any) -> int | None:
    if isinstance(value, dict):
        parts = value.get("date-parts")
        if (
            isinstance(parts, list)
            and parts
            and isinstance(parts[0], list)
            and parts[0]
            and isinstance(parts[0][0], int)
        ):
            return parts[0][0]
    return None


def normalize_provider_record(
    provider: str, identifier: str, payload: dict[str, Any], retrieved_at: str
) -> MetadataObservation:
    normalizers = {
        "crossref": _normalize_crossref,
        "datacite": _normalize_datacite,
        "pubmed": _normalize_pubmed,
        "orcid": _normalize_orcid,
        "ror": _normalize_ror,
        "unpaywall": _normalize_unpaywall,
    }
    try:
        normalize = normalizers[provider]
    except KeyError as error:
        raise ValueError(f"Unsupported metadata provider: {provider}.") from error
    return normalize(identifier, payload, retrieved_at)


def validate_identifier(provider: str, identifier: str) -> tuple[str, str]:
    value = identifier.strip()
    if provider in ("crossref", "datacite", "unpaywall"):
        doi = normalize_doi(value)
        if not doi or not DOI_PATTERN.fullmatch(doi):
            raise ValueError(f"{provider} requires a DOI identifier.")
        return "doi", doi
    if provider == "pubmed":
        value = value.removeprefix("PMID:").strip()
        if not value.isdigit():
            raise ValueError("pubmed requires a numeric PMID.")
        return "pmid", value
    if provider == "orcid":
        value = value.removeprefix("https://orcid.org/").upper()
        if not ORCID_PATTERN.fullmatch(value):
            raise ValueError(
                "orcid requires an ORCID iD in 0000-0000-0000-0000 format."
            )
        return "orcid", value
    if provider == "ror":
        value = value.removeprefix("https://ror.org/").lower()
        if not ROR_PATTERN.fullmatch(value):
            raise ValueError("ror requires a ROR identifier.")
        return "ror", value
    if provider not in PROVIDERS:
        raise ValueError(f"Unsupported metadata provider: {provider}.")
    raise ValueError(f"No identifier validation is defined for {provider}.")


async def _request_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    delay: float,
) -> dict[str, Any]:
    last_error: Exception | None = None
    for attempt in range(5):
        try:
            response = await client.get(url, params=params, headers=headers)
        except httpx.TransportError as error:
            last_error = error
            if attempt == 4:
                raise
            await asyncio.sleep(min(2**attempt, 30))
            continue
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 4:
                response.raise_for_status()
            retry_after = response.headers.get("Retry-After")
            try:
                wait = (
                    min(60.0, max(0.0, float(retry_after)))
                    if retry_after
                    else min(2**attempt, 30)
                )
            except ValueError:
                wait = min(2**attempt, 30)
            await asyncio.sleep(wait)
            continue
        response.raise_for_status()
        if delay:
            await asyncio.sleep(delay)
        payload = response.json()
        if not isinstance(payload, dict):
            raise TypeError("Metadata provider returned a non-object JSON response.")
        return payload
    raise RuntimeError("Metadata provider request exhausted retries.") from last_error


async def _orcid_token(client: httpx.AsyncClient) -> str:
    client_id = os.environ.get("ORCID_CLIENT_ID")
    client_secret = os.environ.get("ORCID_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise ValueError(
            "Set ORCID_CLIENT_ID and ORCID_CLIENT_SECRET to read public ORCID records."
        )
    response = await client.post(
        "https://orcid.org/oauth/token",
        data={"grant_type": "client_credentials", "scope": "/read-public"},
        auth=(client_id, client_secret),
        headers={"Accept": "application/json"},
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or not isinstance(
        payload.get("access_token"), str
    ):
        raise TypeError("ORCID token response did not include an access token.")
    return payload["access_token"]


async def _fetch(
    provider: str,
    identifier_type: str,
    identifier: str,
    client: httpx.AsyncClient,
    request_delay: float,
) -> dict[str, Any]:
    encoded = quote(identifier, safe="/")
    if provider == "crossref":
        encoded = quote(identifier, safe="")
        params = (
            {"mailto": os.environ["CROSSREF_MAILTO"]}
            if os.environ.get("CROSSREF_MAILTO")
            else None
        )
        return await _request_json(
            client,
            f"https://api.crossref.org/works/{encoded}",
            params=params,
            delay=request_delay,
        )
    if provider == "datacite":
        return await _request_json(
            client, f"https://api.datacite.org/dois/{encoded}", delay=request_delay
        )
    if provider == "pubmed":
        params = {"db": "pubmed", "id": identifier, "retmode": "json", "version": "2.0"}
        if value := os.environ.get("NCBI_API_KEY"):
            params["api_key"] = value
        if value := os.environ.get("NCBI_EMAIL"):
            params["email"] = value
        return await _request_json(
            client,
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
            params=params,
            delay=request_delay,
        )
    if provider == "orcid":
        token = await _orcid_token(client)
        return await _request_json(
            client,
            f"https://pub.orcid.org/v3.0/{encoded}/record",
            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            delay=request_delay,
        )
    if provider == "ror":
        ror_id = identifier
        return await _request_json(
            client,
            f"https://api.ror.org/v2/organizations/{quote(ror_id, safe='')}",
            delay=request_delay,
        )
    if provider == "unpaywall":
        email = os.environ.get("UNPAYWALL_EMAIL")
        if not email:
            raise ValueError("Set UNPAYWALL_EMAIL to use the Unpaywall API.")
        return await _request_json(
            client,
            f"https://api.unpaywall.org/v2/{encoded}",
            params={"email": email},
            delay=request_delay,
        )
    raise ValueError(f"Unsupported metadata provider: {provider}.")


async def lookup_metadata(
    provider: str, identifier: str, *, request_delay: float = 0.2
) -> MetadataObservation:
    if provider not in PROVIDERS:
        raise ValueError(f"Unsupported metadata provider: {provider}.")
    identifier_type, normalized = validate_identifier(provider, identifier)
    if provider == "pubmed":
        request_delay = max(
            request_delay, 0.1 if os.environ.get("NCBI_API_KEY") else 0.34
        )
    elif provider == "unpaywall":
        request_delay = max(request_delay, 0.9)
    headers = {"User-Agent": "EvidenceGraph/0.1 (optional metadata lookup)"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(30), headers=headers) as client:
        try:
            payload = await _fetch(
                provider, identifier_type, normalized, client, request_delay
            )
        except httpx.HTTPStatusError as error:
            status = "not_found" if error.response.status_code == 404 else "error"
            return MetadataObservation(
                provider,
                identifier_type,
                normalized,
                None,
                datetime.now(UTC).isoformat(),
                status,
                _license_note(provider),
                {},
                f"Provider returned HTTP {error.response.status_code}.",
            )
        except (httpx.HTTPError, ValueError, TypeError, RuntimeError) as error:
            detail = (
                str(error)
                if isinstance(error, (ValueError, TypeError))
                else "Provider request failed; credentials and request URLs are omitted."
            )
            return MetadataObservation(
                provider,
                identifier_type,
                normalized,
                None,
                datetime.now(UTC).isoformat(),
                "error",
                _license_note(provider),
                {},
                detail,
            )
    try:
        return normalize_provider_record(
            provider, normalized, payload, datetime.now(UTC).isoformat()
        )
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        return MetadataObservation(
            provider,
            identifier_type,
            normalized,
            None,
            datetime.now(UTC).isoformat(),
            "error",
            _license_note(provider),
            {},
            f"Provider response did not match the expected schema: {error}",
        )


def _license_note(provider: str) -> str:
    notes = {
        "crossref": "Crossref metadata is openly available; content rights remain separate.",
        "datacite": "DataCite metadata is CC0; record rights statements apply to the described resource.",
        "pubmed": "NCBI bibliographic metadata; rights in linked full text or abstracts are not implied.",
        "orcid": "Public ORCID record data; retain attribution and comply with ORCID Public API terms.",
        "ror": "ROR identifiers and registry metadata are CC0.",
        "unpaywall": "Unpaywall API metadata; a location's license does not establish rights in other copies.",
    }
    return notes[provider]


def _source_url(provider: str, identifier: str) -> str:
    encoded = quote(identifier, safe="/")
    if provider == "crossref":
        encoded = quote(identifier, safe="")
        return f"https://api.crossref.org/works/{encoded}"
    if provider == "datacite":
        return f"https://api.datacite.org/dois/{encoded}"
    if provider == "pubmed":
        return f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?db=pubmed&id={encoded}&retmode=json&version=2.0"
    if provider == "orcid":
        return f"https://pub.orcid.org/v3.0/{encoded}/record"
    if provider == "ror":
        return f"https://api.ror.org/v2/organizations/{encoded}"
    if provider == "unpaywall":
        return f"https://api.unpaywall.org/v2/{encoded}"
    raise ValueError(f"Unsupported metadata provider: {provider}.")


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(value, output, ensure_ascii=False, sort_keys=True, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_observation(output: Path, observation: MetadataObservation) -> dict[str, Any]:
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}.")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    )
    try:
        record = asdict(observation)
        _atomic_json(staging / "observation.json", record)
        digest = hashlib.sha256((staging / "observation.json").read_bytes()).hexdigest()
        manifest = {
            "source": observation.provider,
            "source_url": _source_url(observation.provider, observation.identifier),
            "source_release": "Provider API response at retrieval time",
            "dataset_release_id": f"{observation.provider}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}",
            "source_record_id": observation.source_record_id,
            "identifier_type": observation.identifier_type,
            "identifier": observation.identifier,
            "retrieved_at": observation.retrieved_at,
            "status": observation.status,
            "license_note": observation.license_note,
            "artifact": {"path": "observation.json", "sha256": digest},
            "provenance_note": "Provider-returned fields remain isolated to this source observation; no cross-provider identity match or field precedence is inferred.",
            "complete": observation.status in ("found", "not_found"),
        }
        _atomic_json(staging / "manifest.json", manifest)
        os.replace(staging, output)
        return manifest
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
