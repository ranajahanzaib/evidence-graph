from __future__ import annotations

import hashlib
import re
from typing import Any
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field, field_validator


class OpenAlexWork(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: str
    doi: str | None = None
    title: str | None = None
    publication_year: int | None = None
    type: str | None = None
    cited_by_count: int | None = None
    authorships: list[dict[str, Any]] = Field(default_factory=list)
    primary_location: dict[str, Any] | None = None
    open_access: dict[str, Any] | None = None
    is_retracted: bool | None = None
    has_fulltext: bool | None = None
    referenced_works: list[str] = Field(default_factory=list)
    abstract_inverted_index: dict[str, list[int]] | None = None
    topics: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("title")
    @classmethod
    def require_title(cls, value: str | None) -> str:
        if not value or not value.strip():
            raise ValueError("OpenAlex work has no usable title")
        return value.strip()


def normalize_doi(value: str | None) -> str | None:
    if not value:
        return None
    doi = unquote(value.strip())
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    doi = re.sub(r"^doi:\s*", "", doi, flags=re.IGNORECASE)
    doi = doi.strip().strip("<> ").rstrip(".,;").lower()
    return doi or None


def recover_abstract(index: dict[str, list[int]] | None) -> str | None:
    if not index:
        return None
    last_position = max(
        (position for positions in index.values() for position in positions), default=-1
    )
    if last_position < 0:
        return None
    words = [""] * (last_position + 1)
    for word, positions in index.items():
        for position in positions:
            if 0 <= position < len(words):
                words[position] = word
    text = " ".join(word for word in words if word).strip()
    return text or None


def canonical_work_id(openalex_id: str) -> str:
    """Return a stable source-scoped ID; this does not claim cross-provider resolution."""
    source_id = openalex_id.rstrip("/").lower()
    digest = hashlib.sha256(source_id.encode("utf-8")).hexdigest()[:24]
    return f"egw_{digest}"


def normalize_work(source: OpenAlexWork) -> dict[str, Any]:
    authors = [
        author.get("display_name")
        for authorship in source.authorships
        if (author := authorship.get("author"))
        and isinstance(author.get("display_name"), str)
    ]
    primary_location = source.primary_location or {}
    venue = (primary_location.get("source") or {}).get("display_name")
    open_access = source.open_access or {}
    return {
        "id": canonical_work_id(source.id),
        "source": "OpenAlex",
        "source_id": source.id,
        "identifiers": {"openalex": source.id, "doi": normalize_doi(source.doi)},
        "title": source.title,
        "abstract": recover_abstract(source.abstract_inverted_index),
        "publication_year": source.publication_year,
        "type": source.type,
        "provider_cited_by_count": source.cited_by_count,
        "authors": authors,
        "venue": venue,
        "open_access": open_access.get("is_oa"),
        "is_retracted": source.is_retracted,
        "full_text_available": source.has_fulltext,
        "topics": [
            topic.get("display_name")
            for topic in source.topics
            if topic.get("display_name")
        ],
        "referenced_source_ids": source.referenced_works,
        "identity_resolution": "source_record_only",
    }
