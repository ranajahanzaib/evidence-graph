from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import shutil
import tempfile
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from uuid import uuid4

from evidencegraph_pipeline.normalization import normalize_doi

IDENTIFIER_PRECEDENCE = (
    "doi",
    "pmcid",
    "pmid",
    "arxiv",
    "openalex",
    "semantic_scholar",
    "mag",
    "acl",
    "dblp",
    "corpus_id",
)
CONFLICTING_IDENTIFIER_TYPES = ("doi", "pmcid", "pmid", "arxiv")
FUZZY_TITLE_THRESHOLD = 0.90
FUZZY_YEAR_TOLERANCE = 1
MAX_FUZZY_PAIR_COMPARISONS = 200_000


@dataclass
class WorkObservation:
    ref: str
    provider: str
    source_id: str
    record_id: str | None
    release_ids: set[str] = field(default_factory=set)
    identifiers: dict[str, set[str]] = field(default_factory=dict)
    title: str | None = None
    year: int | None = None
    authors: set[str] = field(default_factory=set)
    metadata_conflicts: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "record_ref": self.ref,
            "provider": self.provider,
            "source_id": self.source_id,
            "internal_record_id": self.record_id,
            "release_ids": sorted(self.release_ids),
            "identifiers": {
                key: sorted(values) for key, values in sorted(self.identifiers.items())
            },
            "title": self.title,
            "publication_year": self.year,
            "authors": sorted(self.authors),
            "metadata_conflicts": self.metadata_conflicts,
        }


def _canonical_identifier(kind: str, value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    text = unquote(str(value)).strip()
    if not text:
        return None
    key = kind.strip().lower().replace("-", "_")
    if key in ("doi", "digital_object_identifier"):
        return normalize_doi(text)
    if key in ("pmid", "pubmed"):
        text = re.sub(
            r"^https?://pubmed\.ncbi\.nlm\.nih\.gov/", "", text, flags=re.IGNORECASE
        )
        text = re.sub(r"^pmid:\s*", "", text, flags=re.IGNORECASE).strip("/")
        return text if text.isdigit() else None
    if key in ("pmc", "pmcid", "pubmedcentral"):
        text = re.sub(
            r"^https?://(?:www\.)?ncbi\.nlm\.nih\.gov/pmc/articles/",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(
            r"^https?://pmc\.ncbi\.nlm\.nih\.gov/articles/",
            "",
            text,
            flags=re.IGNORECASE,
        )
        text = re.sub(r"^pmc(?:id)?:\s*", "", text, flags=re.IGNORECASE).strip("/")
        return text.upper() if text else None
    if key in ("arxiv", "ar_xiv"):
        text = re.sub(
            r"^https?://arxiv\.org/(?:abs|pdf)/", "", text, flags=re.IGNORECASE
        )
        text = re.sub(r"^arxiv:\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\.pdf$", "", text, flags=re.IGNORECASE)
        return text.casefold() or None
    if key in ("openalex", "openalex_work", "work"):
        text = text.rstrip("/").rsplit("/", 1)[-1]
        return (
            text.upper() if re.fullmatch(r"W\d+", text, flags=re.IGNORECASE) else None
        )
    if key in ("semantic_scholar", "semantic_scholar_id", "paper", "s2"):
        return text.casefold().removeprefix("s2:") or None
    if key in ("mag", "acl", "dblp", "corpus_id", "corpusid"):
        return text.casefold() or None
    return None


def _normalized_title(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.findall(r"[^\W_]+", text, flags=re.UNICODE)) or None


def _author_name(value: Any) -> str | None:
    if isinstance(value, str):
        text = value
    elif isinstance(value, dict):
        text = " ".join(
            str(value.get(key, ""))
            for key in (
                "display_name",
                "name",
                "given",
                "family",
                "givenName",
                "familyName",
            )
            if value.get(key)
        )
        # Prefer a supplied full name instead of duplicating its component parts.
        text = value.get("display_name") or value.get("name") or text
    else:
        return None
    normalized = _normalized_title(text)
    if not normalized or len(normalized.split()) < 2:
        return None
    return normalized


def _names(values: Any) -> set[str]:
    if not isinstance(values, list):
        return set()
    return {name for value in values if (name := _author_name(value))}


def _work_from_normalized(
    record: dict[str, Any], release_id: str
) -> WorkObservation | None:
    provider = str(record.get("source") or "unknown")
    source_id = record.get("source_id")
    if not isinstance(source_id, str) or not source_id.strip():
        source_id = str(record.get("id") or "")
    if not source_id:
        return None
    identifiers: dict[str, set[str]] = defaultdict(set)
    raw_ids = record.get("identifiers") or {}
    if isinstance(raw_ids, dict):
        for kind, value in raw_ids.items():
            if normalized := _canonical_identifier(kind, value):
                canonical_kind = (
                    "pmcid"
                    if kind.lower() == "pmc"
                    else "corpus_id"
                    if kind.lower() == "corpusid"
                    else kind.lower()
                )
                identifiers[canonical_kind].add(normalized)
    if provider.casefold() == "openalex":
        if normalized := _canonical_identifier("openalex", source_id):
            identifiers["openalex"].add(normalized)
    elif provider.casefold().startswith("semantic scholar") and (
        normalized := _canonical_identifier("semantic_scholar", source_id)
    ):
        identifiers["semantic_scholar"].add(normalized)
    ref = f"{provider.casefold()}::{source_id.casefold()}"
    year = record.get("publication_year")
    return WorkObservation(
        ref=ref,
        provider=provider,
        source_id=source_id,
        record_id=record.get("id") if isinstance(record.get("id"), str) else None,
        release_ids={release_id} if release_id else set(),
        identifiers=dict(identifiers),
        title=record.get("title") if isinstance(record.get("title"), str) else None,
        year=year if isinstance(year, int) and not isinstance(year, bool) else None,
        authors=_names(record.get("authors")),
    )


def _metadata_work(
    observation: dict[str, Any], release_id: str
) -> list[WorkObservation]:
    provider = str(observation.get("provider") or "unknown")
    identifier_type = str(observation.get("identifier_type") or "")
    identifier = observation.get("identifier")
    fields = observation.get("fields") or {}
    if not isinstance(fields, dict):
        return []
    if provider.casefold() == "orcid":
        return _orcid_work_summaries(observation, fields, release_id)
    if provider.casefold() == "ror":
        return []
    source_id = observation.get("source_record_id") or identifier
    if not isinstance(source_id, str) or not source_id.strip():
        return []
    identifiers: dict[str, set[str]] = defaultdict(set)
    for kind, value in ((identifier_type, identifier),):
        if normalized := _canonical_identifier(kind, value):
            canonical_kind = "pmcid" if kind.lower() == "pmc" else kind.lower()
            identifiers[canonical_kind].add(normalized)
    for kind in ("doi", "pmid", "pmc", "arxiv", "mag", "acl", "dblp"):
        if normalized := _canonical_identifier(kind, fields.get(kind)):
            identifiers["pmcid" if kind == "pmc" else kind].add(normalized)
    article_ids = fields.get("articleids")
    if isinstance(article_ids, list):
        for item in article_ids:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("idtype") or item.get("type") or "")
            value = item.get("value") or item.get("id")
            if normalized := _canonical_identifier(kind, value):
                canonical_kind = (
                    "pmcid" if kind.casefold() in ("pmc", "pmcid") else kind.casefold()
                )
                identifiers[canonical_kind].add(normalized)
    title = fields.get("title") or fields.get("titles")
    if isinstance(title, list):
        if title and isinstance(title[0], dict):
            title = title[0].get("title")
        elif title:
            title = title[0]
    creators = (
        fields.get("creators") or fields.get("author") or fields.get("authors") or []
    )
    year = fields.get("publication_year")
    if year is None:
        year = _year_from_provider(
            fields.get("pubdate") or fields.get("publication_date")
        )
    work = WorkObservation(
        ref=f"{provider.casefold()}::{source_id.casefold()}",
        provider=provider,
        source_id=source_id,
        record_id=source_id,
        release_ids={release_id} if release_id else set(),
        identifiers=dict(identifiers),
        title=title if isinstance(title, str) else None,
        year=year if isinstance(year, int) else None,
        authors=_names(creators),
    )
    return [work]


def _year_from_provider(value: Any) -> int | None:
    if not isinstance(value, str):
        return None
    match = re.search(r"\b(?:1[5-9]\d\d|20\d\d|21\d\d)\b", value)
    return int(match.group(0)) if match else None


def _orcid_work_summaries(
    observation: dict[str, Any], fields: dict[str, Any], release_id: str
) -> list[WorkObservation]:
    orcid = str(
        observation.get("identifier") or observation.get("source_record_id") or ""
    )
    output: list[WorkObservation] = []
    groups = fields.get("works") or []
    for group in groups:
        summaries = group.get("work-summary") or [] if isinstance(group, dict) else []
        for summary in summaries:
            if not isinstance(summary, dict):
                continue
            title_obj = summary.get("title") or {}
            title = (
                (title_obj.get("title") or {}).get("value")
                if isinstance(title_obj, dict)
                else None
            )
            identifiers: dict[str, set[str]] = defaultdict(set)
            external = (summary.get("external-ids") or {}).get("external-id") or []
            for item in external:
                if not isinstance(item, dict):
                    continue
                kind = str(item.get("external-id-type") or "")
                value = item.get("external-id-value")
                if normalized := _canonical_identifier(kind, value):
                    identifiers[
                        "pmcid"
                        if kind.casefold() in ("pmc", "pmcid")
                        else kind.casefold()
                    ].add(normalized)
            put_code = str(summary.get("put-code") or "unknown")
            date_obj = summary.get("publication-date") or {}
            year_obj = date_obj.get("year") or {} if isinstance(date_obj, dict) else {}
            year_text = year_obj.get("value") if isinstance(year_obj, dict) else None
            output.append(
                WorkObservation(
                    ref=f"orcid::{orcid.casefold()}::{put_code}",
                    provider="ORCID",
                    source_id=f"{orcid}:{put_code}",
                    record_id=put_code,
                    release_ids={release_id} if release_id else set(),
                    identifiers=dict(identifiers),
                    title=title if isinstance(title, str) else None,
                    year=int(year_text)
                    if isinstance(year_text, str) and year_text.isdigit()
                    else None,
                    authors=set(),
                )
            )
    return output


def _read_release(input_dir: Path) -> tuple[list[WorkObservation], dict[str, Any]]:
    manifest_path = input_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No release manifest found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not manifest.get("complete"):
        raise ValueError(f"Input release is incomplete: {input_dir}")
    release_id = str(
        manifest.get("dataset_release_id")
        or manifest.get("source_release")
        or input_dir.name
    )
    records: list[WorkObservation] = []
    files: list[Path] = []
    observation_path = input_dir / "observation.json"
    if observation_path.is_file():
        files.append(observation_path)
    elif manifest.get("normalized_pages"):
        files.extend(
            input_dir / entry["path"] for entry in manifest["normalized_pages"]
        )
    elif (input_dir / "normalized-papers.jsonl").is_file():
        files.append(input_dir / "normalized-papers.jsonl")
    else:
        raise ValueError(f"No supported normalized work artifact found in {input_dir}.")
    file_provenance = []
    for path in files:
        if not path.is_file():
            raise FileNotFoundError(f"Input artifact is missing: {path}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        file_provenance.append({"path": path.name, "sha256": digest})
        if path.name == "observation.json":
            observation = json.loads(path.read_text(encoding="utf-8"))
            records.extend(_metadata_work(observation, release_id))
            continue
        with path.open(encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(
                        f"Invalid JSON at {path}:{line_number}."
                    ) from error
                if not isinstance(value, dict):
                    continue
                record = _work_from_normalized(value, release_id)
                if record:
                    records.append(record)
    return records, {
        "path": str(input_dir),
        "dataset_release_id": release_id,
        "source": manifest.get("source"),
        "source_url": manifest.get("source_url"),
        "retrieved_at": manifest.get("retrieved_at")
        or manifest.get("retrieved_at_completed")
        or manifest.get("retrieved_at_started"),
        "license_note": manifest.get("license_note") or manifest.get("data_license"),
        "manifest_sha256": hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
        "artifacts": file_provenance,
    }


def _merge_duplicate_source_records(
    records: list[WorkObservation],
) -> list[WorkObservation]:
    by_ref: dict[str, WorkObservation] = {}
    for record in records:
        prior = by_ref.get(record.ref)
        if prior is None:
            by_ref[record.ref] = record
            continue
        prior.release_ids.update(record.release_ids)
        for kind in set(prior.identifiers) | set(record.identifiers):
            left = prior.identifiers.get(kind, set())
            right = record.identifiers.get(kind, set())
            if left and right and left.isdisjoint(right):
                prior.metadata_conflicts.append(
                    {"field": f"identifier:{kind}", "values": sorted(left | right)}
                )
                prior.identifiers.pop(kind, None)
            elif not left:
                prior.identifiers[kind] = set(right)
        if (
            prior.title
            and record.title
            and _normalized_title(prior.title) != _normalized_title(record.title)
        ):
            prior.metadata_conflicts.append(
                {"field": "title", "values": sorted({prior.title, record.title})}
            )
        elif not prior.title:
            prior.title = record.title
        if (
            prior.year is not None
            and record.year is not None
            and prior.year != record.year
        ):
            prior.metadata_conflicts.append(
                {
                    "field": "publication_year",
                    "values": sorted({prior.year, record.year}),
                }
            )
        elif prior.year is None:
            prior.year = record.year
        prior.authors.update(record.authors)
    return sorted(by_ref.values(), key=lambda item: item.ref)


def _pair_key(left: str, right: str) -> tuple[str, str]:
    return tuple(sorted((left, right)))


def _pair_conflicts(
    left: WorkObservation, right: WorkObservation
) -> list[dict[str, Any]]:
    conflicts = []
    for kind in CONFLICTING_IDENTIFIER_TYPES:
        a = left.identifiers.get(kind, set())
        b = right.identifiers.get(kind, set())
        if a and b and a.isdisjoint(b):
            conflicts.append(
                {"identifier_type": kind, "left": sorted(a), "right": sorted(b)}
            )
    return conflicts


class _UnionFind:
    def __init__(self, values: list[str]) -> None:
        self.parent = {value: value for value in values}
        self.members = {value: {value} for value in values}

    def find(self, value: str) -> str:
        parent = self.parent[value]
        if parent != value:
            self.parent[value] = self.find(parent)
        return self.parent[value]

    def union(self, left: str, right: str) -> None:
        a, b = self.find(left), self.find(right)
        if a != b:
            root, child = min(a, b), max(a, b)
            self.parent[child] = root
            self.members[root].update(self.members.pop(child))

    def conflicts_across(
        self, left: str, right: str, lookup: dict[str, WorkObservation]
    ) -> list[dict[str, Any]]:
        conflicts = []
        for left_ref in sorted(self.members[self.find(left)]):
            for right_ref in sorted(self.members[self.find(right)]):
                conflicts.extend(_pair_conflicts(lookup[left_ref], lookup[right_ref]))
        return conflicts


def _exact_links(
    records: list[WorkObservation],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    by_identifier: dict[tuple[str, str], list[str]] = defaultdict(list)
    lookup = {record.ref: record for record in records}
    for record in records:
        for kind, values in record.identifiers.items():
            for value in values:
                by_identifier[(kind, value)].append(record.ref)
    evidence_by_pair: dict[
        tuple[str, str], dict[tuple[str, str], list[dict[str, Any]]]
    ] = defaultdict(lambda: defaultdict(list))
    for (kind, value), refs in by_identifier.items():
        unique = sorted(set(refs))
        for left_ref, right_ref in itertools.combinations(unique, 2):
            evidence_by_pair[_pair_key(left_ref, right_ref)][(kind, value)].append(
                {"identifier_type": kind, "value": value}
            )

    links: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    union = _UnionFind([record.ref for record in records])
    for (left_ref, right_ref), shared in sorted(evidence_by_pair.items()):
        left, right = lookup[left_ref], lookup[right_ref]
        shared_types = {kind for kind, _ in shared}
        conflicts = _pair_conflicts(left, right)
        if not conflicts:
            conflicts = union.conflicts_across(left_ref, right_ref, lookup)
        shared_ids = [
            entry
            for kind in IDENTIFIER_PRECEDENCE
            for key, evidence in sorted(shared.items())
            if key[0] == kind
            for entry in evidence
        ]
        if conflicts:
            candidates.append(
                {
                    "left": left_ref,
                    "right": right_ref,
                    "match_method": "exact_identifier_conflict",
                    "match_confidence": None,
                    "review_status": "needs_review",
                    "shared_identifiers": shared_ids,
                    "conflicting_identifiers": conflicts,
                    "evidence": [
                        "An exact identifier is shared, but another record in the proposed identity group has a conflicting exact identifier."
                    ],
                }
            )
            continue
        methods = sorted(
            shared_types,
            key=lambda kind: (
                IDENTIFIER_PRECEDENCE.index(kind)
                if kind in IDENTIFIER_PRECEDENCE
                else len(IDENTIFIER_PRECEDENCE)
            ),
        )
        link = {
            "left": left_ref,
            "right": right_ref,
            "match_method": "exact_identifier",
            "identifier_precedence": methods,
            "match_confidence": 1.0,
            "review_status": "resolved",
            "shared_identifiers": shared_ids,
            "metadata_differences": _metadata_differences(left, right),
            "evidence": [
                "At least one source identifier matches exactly after type-specific normalization."
            ],
        }
        links.append(link)
        union.union(left_ref, right_ref)
    groups: dict[str, list[str]] = defaultdict(list)
    for record in records:
        groups[union.find(record.ref)].append(record.ref)
    clusters = [sorted(members) for members in groups.values() if len(members) > 1]
    clusters.sort(key=lambda values: values[0])
    cluster_by_ref = {
        ref: f"identity-{index:06d}"
        for index, members in enumerate(clusters, start=1)
        for ref in members
    }
    for link in links:
        link["identity_group"] = cluster_by_ref[link["left"]]
    return links, candidates, cluster_by_ref


def _metadata_differences(
    left: WorkObservation, right: WorkObservation
) -> list[dict[str, Any]]:
    differences = []
    if left.year is not None and right.year is not None and left.year != right.year:
        differences.append(
            {"field": "publication_year", "left": left.year, "right": right.year}
        )
    if (
        left.title
        and right.title
        and _normalized_title(left.title) != _normalized_title(right.title)
    ):
        differences.append({"field": "title", "left": left.title, "right": right.title})
    return differences


def _fuzzy_candidates(
    records: list[WorkObservation], exact_pairs: set[tuple[str, str]]
) -> tuple[list[dict[str, Any]], bool]:
    by_author_year: dict[tuple[str, int], list[str]] = defaultdict(list)
    lookup = {record.ref: record for record in records}
    for record in records:
        if record.year is None:
            continue
        for author in record.authors:
            by_author_year[(author, record.year)].append(record.ref)
    candidate_pairs: set[tuple[str, str]] = set()
    truncated = False
    for (author, year), refs in by_author_year.items():
        for adjacent_year in (
            year - FUZZY_YEAR_TOLERANCE,
            year,
            year + FUZZY_YEAR_TOLERANCE,
        ):
            for other_ref in by_author_year.get((author, adjacent_year), []):
                for ref in refs:
                    pair = _pair_key(ref, other_ref)
                    if pair[0] == pair[1] or pair in exact_pairs:
                        continue
                    candidate_pairs.add(pair)
                    if len(candidate_pairs) >= MAX_FUZZY_PAIR_COMPARISONS:
                        truncated = True
                        break
                if truncated:
                    break
            if truncated:
                break
        if truncated:
            break
    output = []
    for left_ref, right_ref in sorted(candidate_pairs):
        left, right = lookup[left_ref], lookup[right_ref]
        if left.provider.casefold() == right.provider.casefold():
            continue
        left_title, right_title = (
            _normalized_title(left.title),
            _normalized_title(right.title),
        )
        if not left_title or not right_title:
            continue
        similarity = SequenceMatcher(
            None, left_title, right_title, autojunk=False
        ).ratio()
        if similarity < FUZZY_TITLE_THRESHOLD:
            continue
        shared_authors = sorted(left.authors & right.authors)
        if not shared_authors:
            continue
        author_overlap = len(shared_authors) / max(1, len(left.authors | right.authors))
        output.append(
            {
                "left": left_ref,
                "right": right_ref,
                "match_method": "fuzzy_title_with_author_and_year_evidence",
                "match_confidence": None,
                "heuristic_score": round(0.75 * similarity + 0.25 * author_overlap, 4),
                "score_is_probability": False,
                "review_status": "needs_human_review",
                "shared_identifiers": [],
                "conflicting_identifiers": _pair_conflicts(left, right),
                "evidence": {
                    "normalized_title_similarity": round(similarity, 4),
                    "shared_author_names": shared_authors,
                    "publication_years": [left.year, right.year],
                    "publication_year_difference": abs(left.year - right.year),
                    "title_normalization": "Unicode NFKC, case-folding, and punctuation-insensitive token spacing; no transliteration.",
                },
            }
        )
    return output, truncated


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            for row in rows:
                output.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def resolve_identity_releases(input_dirs: list[Path], output: Path) -> dict[str, Any]:
    if not input_dirs:
        raise ValueError("At least one normalized release directory is required.")
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}.")
    observations: list[WorkObservation] = []
    inputs: list[dict[str, Any]] = []
    for input_dir in input_dirs:
        records, provenance = _read_release(input_dir)
        observations.extend(records)
        inputs.append(provenance)
    records = _merge_duplicate_source_records(observations)
    links, exact_candidates, cluster_by_ref = _exact_links(records)
    exact_pairs = {
        _pair_key(row["left"], row["right"]) for row in exact_candidates + links
    }
    fuzzy, fuzzy_truncated = _fuzzy_candidates(records, exact_pairs)
    candidates = sorted(
        exact_candidates + fuzzy,
        key=lambda row: (row["left"], row["right"], row["match_method"]),
    )
    involved = {
        ref for row in links + candidates for ref in (row["left"], row["right"])
    }
    unresolved = [record.as_dict() for record in records if record.ref not in involved]
    clusters_map: dict[str, list[str]] = defaultdict(list)
    for ref, identity_group in cluster_by_ref.items():
        clusters_map[identity_group].append(ref)
    clusters = [
        {"identity_group": key, "members": sorted(value)}
        for key, value in sorted(clusters_map.items())
    ]
    identifier_counts: dict[str, int] = defaultdict(int)
    for record in records:
        for kind, values in record.identifiers.items():
            identifier_counts[kind] += len(values)
    input_digest = hashlib.sha256(
        json.dumps(inputs, sort_keys=True).encode()
    ).hexdigest()
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(
        tempfile.mkdtemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    )
    try:
        _write_jsonl(staging / "identity-links.jsonl", links)
        _write_jsonl(staging / "identity-candidates.jsonl", candidates)
        _write_jsonl(staging / "unresolved-records.jsonl", unresolved)
        _write_jsonl(staging / "identity-groups.jsonl", clusters)
        artifact_names = (
            "identity-links.jsonl",
            "identity-candidates.jsonl",
            "unresolved-records.jsonl",
            "identity-groups.jsonl",
        )
        artifacts = {
            name: {
                "sha256": hashlib.sha256((staging / name).read_bytes()).hexdigest(),
                "bytes": (staging / name).stat().st_size,
            }
            for name in artifact_names
        }
        report = {
            "source": "EvidenceGraph conservative identity resolution",
            "dataset_release_id": f"identity-resolution-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}",
            "retrieved_at": datetime.now(UTC).isoformat(),
            "inputs": inputs,
            "input_manifest_sha256": input_digest,
            "matching_policy": {
                "exact_identifier_precedence": list(IDENTIFIER_PRECEDENCE),
                "fuzzy_title_threshold": FUZZY_TITLE_THRESHOLD,
                "fuzzy_year_tolerance": FUZZY_YEAR_TOLERANCE,
                "fuzzy_pair_comparison_limit": MAX_FUZZY_PAIR_COMPARISONS,
                "fuzzy_matches_are_never_merged": True,
                "identifier_conflicts_require_review": True,
                "title_normalization": "Unicode NFKC and case-folding; no transliteration or translated-title equivalence is inferred.",
            },
            "quality_report": {
                "source_records": len(records),
                "exact_resolved_pair_links": len(links),
                "exact_identity_groups": len(clusters),
                "review_candidates": len(candidates),
                "unresolved_records": len(unresolved),
                "source_metadata_conflict_records": sum(
                    bool(record.metadata_conflicts) for record in records
                ),
                "candidate_generation_truncated": fuzzy_truncated,
                "identifier_observations_by_type": dict(
                    sorted(identifier_counts.items())
                ),
                "ground_truth_available": False,
                "precision_recall_metrics": None,
                "limitations": [
                    "Counts describe only the supplied release artifacts and do not estimate corpus coverage.",
                    "Fuzzy scores are ranking aids, not calibrated match probabilities; all fuzzy pairs require human review.",
                    "Names are not identity keys. Matching requires a similar title, publication years within the configured tolerance, and a shared full author name.",
                    "Non-Latin and translated titles are retained as Unicode text but are not transliterated or treated as translations.",
                    "Version and preprint conflicts are reported for review rather than automatically merged.",
                ],
            },
            "artifacts": artifacts,
            "complete": True,
        }
        (staging / "manifest.json").write_text(
            json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(staging, output)
        return report
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise
