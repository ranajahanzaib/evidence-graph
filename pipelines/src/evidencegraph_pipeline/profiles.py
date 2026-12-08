from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from evidencegraph_pipeline.normalization import normalize_doi


def _work_id(value: str) -> str:
    candidate = value.strip().rstrip("/")
    if candidate.startswith("https://openalex.org/"):
        candidate = candidate.removeprefix("https://openalex.org/")
    if not candidate[:1].upper() == "W" or not candidate[1:].isdigit():
        raise ValueError(f"Expected an OpenAlex work ID or DOI, got {value!r}.")
    return f"W{candidate[1:]}"


def _topic_id(value: str) -> str:
    candidate = value.strip().rstrip("/")
    if candidate.startswith("https://openalex.org/"):
        candidate = candidate.removeprefix("https://openalex.org/")
    if not candidate[:1].upper() == "T" or not candidate[1:].isdigit():
        raise ValueError(f"Expected an OpenAlex topic ID, got {value!r}.")
    return f"T{candidate[1:]}"


class DatasetProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    query: str | None = Field(default=None, max_length=240)
    topic_ids: list[str] = Field(default_factory=list, max_length=100)
    from_year: int | None = Field(default=None, ge=1500, le=3000)
    to_year: int | None = Field(default=None, ge=1500, le=3000)
    seed_works: list[str] = Field(default_factory=list, max_length=100)
    dois: list[str] = Field(default_factory=list, max_length=10000)
    doi_file: str | None = None
    include_references: bool = False
    include_citing_works: bool = False
    max_records: int = Field(default=100, ge=1, le=100000)
    per_page: int = Field(default=100, ge=1, le=100)
    request_delay: float = Field(default=0.2, ge=0, le=60)
    sample_seed: int | None = Field(default=None, ge=0, le=2147483647)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str | None) -> str | None:
        return value.strip() if value and value.strip() else None

    @field_validator("topic_ids")
    @classmethod
    def normalize_topics(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(_topic_id(value) for value in values))

    @field_validator("seed_works")
    @classmethod
    def normalize_seeds(cls, values: list[str]) -> list[str]:
        output: list[str] = []
        for value in values:
            doi = normalize_doi(value)
            normalized = doi if doi and doi.startswith("10.") else _work_id(value)
            if normalized not in output:
                output.append(normalized)
        return output

    @field_validator("dois")
    @classmethod
    def normalize_dois(cls, values: list[str]) -> list[str]:
        output: list[str] = []
        for value in values:
            doi = normalize_doi(value)
            if not doi or not doi.startswith("10."):
                raise ValueError(f"Invalid DOI in profile: {value!r}.")
            if doi not in output:
                output.append(doi)
        return output

    @model_validator(mode="after")
    def validate_profile(self) -> DatasetProfile:
        if self.from_year and self.to_year and self.from_year > self.to_year:
            raise ValueError("from_year must be earlier than or equal to to_year.")
        if not any(
            (
                self.query,
                self.topic_ids,
                self.from_year is not None,
                self.to_year is not None,
                self.seed_works,
                self.dois,
                self.doi_file,
            )
        ):
            raise ValueError(
                "A profile needs a query, topic/year range, seed work, or DOI list."
            )
        if self.sample_seed is not None and not (self.query or self.topic_ids):
            raise ValueError("sample_seed requires a query or topic selection.")
        if (
            self.include_references or self.include_citing_works
        ) and not self.seed_works:
            raise ValueError("Citation-neighborhood expansion requires seed_works.")
        return self


def load_profile(path: Path) -> tuple[DatasetProfile, dict[str, Any]]:
    """Load and validate a TOML dataset profile and return its canonical config."""
    with path.open("rb") as source:
        raw = tomllib.load(source)
    try:
        profile = DatasetProfile.model_validate(raw)
    except ValidationError as error:
        raise ValueError(f"Invalid dataset profile {path}: {error}") from error

    dois = list(profile.dois)
    doi_path: Path | None = None
    if profile.doi_file:
        doi_path = (path.parent / profile.doi_file).resolve()
        if not doi_path.is_file():
            raise FileNotFoundError(f"DOI list does not exist: {doi_path}")
        for line_number, line in enumerate(
            doi_path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            value = line.strip()
            if not value or value.startswith("#"):
                continue
            normalized = normalize_doi(value)
            if not normalized or not normalized.startswith("10."):
                raise ValueError(f"Invalid DOI at {doi_path}:{line_number}.")
            if normalized not in dois:
                dois.append(normalized)

    if len(dois) > 10000:
        raise ValueError("A profile may import at most 10,000 DOI values.")
    canonical = profile.model_dump(mode="json")
    canonical["dois"] = dois
    if profile.doi_file:
        canonical["doi_file"] = profile.doi_file
        canonical["doi_file_sha256"] = _sha256(doi_path) if doi_path else None
    return profile.model_copy(update={"dois": dois}), canonical


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def selection_filter(profile: DatasetProfile) -> str | None:
    clauses: list[str] = []
    if profile.topic_ids:
        clauses.append(f"topics.id:{'|'.join(profile.topic_ids)}")
    if profile.from_year:
        clauses.append(f"from_publication_date:{profile.from_year}-01-01")
    if profile.to_year:
        clauses.append(f"to_publication_date:{profile.to_year}-12-31")
    return ",".join(clauses) or None


def batched(values: list[str], size: int = 100) -> list[list[str]]:
    return [values[start : start + size] for start in range(0, len(values), size)]
