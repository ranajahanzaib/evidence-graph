from __future__ import annotations

import asyncio
import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

BASE_URL = "https://api.semanticscholar.org/graph/v1"
PAPER_FIELDS = "paperId,corpusId,externalIds,title,abstract,year,publicationDate,venue,authors,citationCount,referenceCount,fieldsOfStudy"
RELATION_FIELDS = "contexts,intents,isInfluential,citingPaper.paperId,citingPaper.title,citingPaper.year,citedPaper.paperId,citedPaper.title,citedPaper.year"


def _atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for record in records:
                f.write(
                    json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
                )
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_paper(paper: dict[str, Any], retrieved_at: str) -> dict[str, Any]:
    paper_id = paper.get("paperId")
    if not isinstance(paper_id, str) or not paper_id:
        raise ValueError("Semantic Scholar record has no paperId")
    source_id = f"S2:{paper_id}"
    internal = "egw_" + hashlib.sha256(source_id.lower().encode()).hexdigest()[:24]
    external = paper.get("externalIds") or {}
    return {
        "id": internal,
        "source": "Semantic Scholar",
        "source_id": source_id,
        "identifiers": {
            "semantic_scholar": source_id,
            "doi": external.get("DOI"),
            "arxiv": external.get("ArXiv"),
            "pmid": external.get("PubMed"),
            "pmc": external.get("PubMedCentral"),
            "mag": external.get("MAG"),
            "acl": external.get("ACL"),
            "dblp": external.get("DBLP"),
            "corpus_id": paper.get("corpusId"),
        },
        "title": paper.get("title"),
        "abstract": paper.get("abstract"),
        "publication_year": paper.get("year"),
        "publication_date": paper.get("publicationDate"),
        "type": None,
        "venue": paper.get("venue"),
        "authors": [
            a.get("name")
            for a in paper.get("authors") or []
            if isinstance(a, dict) and a.get("name")
        ],
        "provider_cited_by_count": paper.get("citationCount"),
        "topics": paper.get("fieldsOfStudy") or [],
        "field_availability": {
            key: key in paper and paper[key] is not None
            for key in (
                "title",
                "abstract",
                "year",
                "publicationDate",
                "venue",
                "authors",
                "citationCount",
                "referenceCount",
                "fieldsOfStudy",
            )
        },
        "relationships": [],
        "retrieved_at": retrieved_at,
    }


async def _get(
    client: httpx.AsyncClient, url: str, params: dict[str, Any], delay: float
) -> dict[str, Any]:
    for attempt in range(6):
        try:
            response = await client.get(url, params=params)
        except httpx.TransportError:
            if attempt == 5:
                raise
            await asyncio.sleep(min(2**attempt, 30))
            continue
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == 5:
                response.raise_for_status()
            retry = response.headers.get("Retry-After")
            try:
                seconds = (
                    min(60.0, max(0.0, float(retry))) if retry else min(2**attempt, 30)
                )
            except ValueError:
                seconds = min(2**attempt, 30)
            await asyncio.sleep(seconds)
            continue
        response.raise_for_status()
        if delay:
            await asyncio.sleep(delay)
        data = response.json()
        if not isinstance(data, dict):
            raise TypeError("Semantic Scholar returned a non-object response")
        return data
    raise RuntimeError("Semantic Scholar request exhausted retries")


async def acquire_semanticscholar(
    *,
    query: str,
    output: Path,
    max_records: int = 100,
    per_page: int = 100,
    request_delay: float = 1.0,
    resume: bool = False,
    display_contexts: bool = False,
) -> dict[str, Any]:
    if not query.strip() or not 1 <= max_records <= 1000 or not 1 <= per_page <= 100:
        raise ValueError(
            "query must be nonempty, max_records between 1 and 1000, and per_page between 1 and 100"
        )
    output.mkdir(parents=True, exist_ok=True)
    checkpoint_path, manifest_path = (
        output / "checkpoint.json",
        output / "manifest.json",
    )
    if checkpoint_path.exists() and not resume:
        raise FileExistsError(
            f"{checkpoint_path} exists; pass --resume or choose a new output directory"
        )
    if resume and checkpoint_path.exists():
        state = json.loads(checkpoint_path.read_text())
        if (
            state["query"],
            state["max_records"],
            state["per_page"],
            state.get("display_contexts", False),
        ) != (
            query.strip(),
            max_records,
            per_page,
            display_contexts,
        ):
            raise ValueError(
                "Resume configuration differs from the saved query or limits"
            )
        offset, papers, relations, started, release_id = (
            state["offset"],
            state["papers"],
            state["relationships"],
            state["retrieved_at_started"],
            state["dataset_release_id"],
        )
    else:
        offset, papers, relations = 0, [], []
        started = datetime.now(UTC).isoformat()
        release_id = f"semanticscholar-api-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid4().hex[:8]}"
    headers = {"User-Agent": "EvidenceGraph/0.1 (Semantic Scholar acquisition)"}
    if key := os.environ.get("SEMANTIC_SCHOLAR_API_KEY"):
        headers["x-api-key"] = key
    async with httpx.AsyncClient(timeout=httpx.Timeout(60), headers=headers) as client:
        while len(papers) < max_records:
            page = await _get(
                client,
                f"{BASE_URL}/paper/search",
                {
                    "query": query.strip(),
                    "fields": PAPER_FIELDS,
                    "limit": min(per_page, max_records - len(papers)),
                    "offset": offset,
                },
                request_delay,
            )
            data = page.get("data")
            if not isinstance(data, list):
                raise TypeError("Semantic Scholar search response has no data list")
            if not data:
                break
            retrieved = datetime.now(UTC).isoformat()
            for p in data:
                try:
                    paper = normalize_paper(p, retrieved)
                except (ValueError, TypeError):
                    continue
                papers.append(paper)
                pid = p["paperId"]
                for kind, endpoint, related_key in (
                    ("references", "references", "citedPaper"),
                    ("citations", "citations", "citingPaper"),
                ):
                    rel_offset = 0
                    while True:
                        rel_page = await _get(
                            client,
                            f"{BASE_URL}/paper/{pid}/{endpoint}",
                            {
                                "fields": RELATION_FIELDS,
                                "limit": 1000,
                                "offset": rel_offset,
                            },
                            request_delay,
                        )
                        rel_data = rel_page.get("data") or []
                        for rel in rel_data:
                            target = rel.get(related_key) or {}
                            if not target.get("paperId"):
                                continue
                            relations.append(
                                {
                                    "direction": kind,
                                    "paper_id": pid,
                                    "related_paper_id": target["paperId"],
                                    "contexts": rel.get("contexts") or [],
                                    "intents": rel.get("intents") or [],
                                    "is_influential": rel.get("isInfluential"),
                                    "related_title": target.get("title"),
                                    "related_year": target.get("year"),
                                    "retrieved_at": retrieved,
                                }
                            )
                        if len(rel_data) < 1000:
                            break
                        rel_offset = rel_page.get("next", rel_offset + len(rel_data))
            offset += len(data)
            _jsonl(output / "normalized-papers.jsonl", papers)
            _jsonl(output / "relationships.jsonl", relations)
            _atomic(
                checkpoint_path,
                {
                    "query": query.strip(),
                    "max_records": max_records,
                    "per_page": per_page,
                    "display_contexts": display_contexts,
                    "offset": offset,
                    "papers": papers,
                    "relationships": relations,
                    "retrieved_at_started": started,
                    "dataset_release_id": release_id,
                },
            )
            if len(data) < min(per_page, max_records - len(papers) + len(data)):
                break
    manifest = {
        "source": "Semantic Scholar Academic Graph API",
        "source_release": "API records at retrieval time",
        "dataset_release_id": release_id,
        "query": query.strip(),
        "retrieved_at_started": started,
        "retrieved_at_completed": datetime.now(UTC).isoformat(),
        "requested_records": max_records,
        "records_received": len(papers),
        "records_normalized": len(papers),
        "records_quarantined": 0,
        "relationship_observations": len(relations),
        "citation_contexts_display_permitted": display_contexts,
        "data_license": "Refer to Semantic Scholar dataset and API terms; per-record license unavailable in API response.",
        "complete": True,
        "provenance_note": "Semantic Scholar IDs, relationships, citation contexts, intents, and influential indicators are source observations. This adapter does not infer agreement, correctness, or cross-provider identity.",
    }
    _atomic(manifest_path, manifest)
    return manifest


def import_semanticscholar_jsonl(
    source: Path,
    output: Path,
    *,
    source_release: str,
    dataset_kind: str = "papers",
    display_contexts: bool = False,
) -> dict[str, Any]:
    """Normalize an authorized Semantic Scholar bulk JSONL export without downloading gated data."""
    if dataset_kind not in {"papers", "citations"}:
        raise ValueError("dataset_kind must be papers or citations")
    retrieved = datetime.now(UTC).isoformat()
    output.mkdir(parents=True, exist_ok=True)
    paper_path, relation_path = (
        output / "normalized-papers.jsonl",
        output / "relationships.jsonl",
    )
    paper_fd, paper_tmp = tempfile.mkstemp(prefix=f".{paper_path.name}.", dir=output)
    relation_fd, relation_tmp = tempfile.mkstemp(
        prefix=f".{relation_path.name}.", dir=output
    )
    paper_count = relation_count = input_count = 0
    try:
        with (
            os.fdopen(paper_fd, "w", encoding="utf-8") as paper_out,
            os.fdopen(relation_fd, "w", encoding="utf-8") as relation_out,
            source.open(encoding="utf-8") as stream,
        ):
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                raw = json.loads(line)
                if not isinstance(raw, dict):
                    raise TypeError(f"JSONL record {line_number} is not an object")
                input_count += 1
                if dataset_kind == "papers":
                    paper_out.write(
                        json.dumps(normalize_paper(raw, retrieved), ensure_ascii=False)
                        + "\n"
                    )
                    paper_count += 1
                    for kind, field in (
                        ("references", "references"),
                        ("citations", "citations"),
                    ):
                        for rel in raw.get(field) or []:
                            target = (
                                rel.get("paper")
                                or rel.get("citedPaper")
                                or rel.get("citingPaper")
                                or {}
                            )
                            if target.get("paperId"):
                                observation = {
                                    "direction": kind,
                                    "paper_id": raw["paperId"],
                                    "related_paper_id": target["paperId"],
                                    "contexts": rel.get("contexts") or [],
                                    "intents": rel.get("intents") or [],
                                    "is_influential": rel.get("isInfluential"),
                                    "related_title": target.get("title"),
                                    "related_year": target.get("year"),
                                    "retrieved_at": retrieved,
                                }
                                relation_out.write(
                                    json.dumps(observation, ensure_ascii=False) + "\n"
                                )
                                relation_count += 1
                else:
                    citing = raw.get("citingPaperId") or (
                        raw.get("citingPaper") or {}
                    ).get("paperId")
                    cited = raw.get("citedPaperId") or (
                        raw.get("citedPaper") or {}
                    ).get("paperId")
                    if citing and cited:
                        observation = {
                            "direction": "references",
                            "paper_id": citing,
                            "related_paper_id": cited,
                            "contexts": raw.get("contexts") or [],
                            "intents": raw.get("intents") or [],
                            "is_influential": raw.get("isInfluential"),
                            "related_title": None,
                            "related_year": None,
                            "retrieved_at": retrieved,
                        }
                        relation_out.write(
                            json.dumps(observation, ensure_ascii=False) + "\n"
                        )
                        relation_count += 1
            for file in (paper_out, relation_out):
                file.flush()
                os.fsync(file.fileno())
        os.replace(paper_tmp, paper_path)
        os.replace(relation_tmp, relation_path)
    finally:
        for temporary in (paper_tmp, relation_tmp):
            if os.path.exists(temporary):
                os.unlink(temporary)
    manifest = {
        "source": "Semantic Scholar Academic Graph Dataset",
        "source_release": source_release,
        "dataset_kind": dataset_kind,
        "source_artifact": {
            "path": source.name,
            "sha256": _sha256_file(source),
            "bytes": source.stat().st_size,
        },
        "dataset_release_id": f"semanticscholar-dataset-{uuid4().hex[:12]}",
        "retrieved_at_started": retrieved,
        "retrieved_at_completed": retrieved,
        "records_received": input_count,
        "records_normalized": paper_count,
        "records_quarantined": 0,
        "relationship_observations": relation_count,
        "citation_contexts_display_permitted": display_contexts,
        "data_license": "Refer to the supplied dataset release terms; per-record license unavailable unless present in source data.",
        "complete": True,
        "provenance_note": "Imported from a user-supplied authorized dataset artifact; no records or links are inferred.",
    }
    _atomic(output / "manifest.json", manifest)
    return manifest
