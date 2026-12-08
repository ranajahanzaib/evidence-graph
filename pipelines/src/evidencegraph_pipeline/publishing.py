from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


def _read_records(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if path.exists():
        with path.open(encoding="utf-8") as source:
            for line in source:
                if line.strip():
                    records.append(json.loads(line))
    return records


def _track_semanticscholar_relationship(
    report: dict[str, Any],
    seen_edges: set[tuple[str, str]],
    citing: str,
    cited: str,
    years: dict[str, int | None],
) -> bool:
    if citing == cited:
        report["self_references_skipped"] += 1
        return False
    edge = (citing, cited)
    if edge in seen_edges:
        report["duplicate_references_in_source"] += 1
        return True
    seen_edges.add(edge)
    citing_year = years.get(citing)
    cited_year = years.get(cited)
    if citing_year is not None and cited_year is not None and cited_year > citing_year:
        report["chronology_anomalies_preserved"] += 1
        if len(report["chronology_anomaly_examples"]) < 10:
            report["chronology_anomaly_examples"].append(
                {
                    "citing_work_id": citing,
                    "citing_year": citing_year,
                    "cited_work_id": cited,
                    "cited_year": cited_year,
                }
            )
    return True


def _provider_id(value: str) -> str:
    return value.rstrip("/").lower()


def publish_openalex_release(input_dir: Path, database_url: str) -> dict[str, Any]:
    manifest_path = input_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No acquisition manifest found at {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("source") not in (
        "OpenAlex Works API",
        "OpenAlex Works Snapshot JSONL",
    ):
        raise ValueError("The release manifest is not an OpenAlex works acquisition.")
    if not manifest.get("complete"):
        raise ValueError(
            "Only a completed acquisition can be published. Resume the acquisition first."
        )
    release_id = manifest.get("dataset_release_id")
    if not release_id:
        raise ValueError("The acquisition manifest has no dataset release ID.")

    page_paths = sorted(input_dir.glob("normalized-*.jsonl"))
    report: dict[str, Any] = {
        "dataset_release_id": release_id,
        "source": "OpenAlex",
        "published_at": datetime.now(UTC).isoformat(),
        "works_upserted": 0,
        "references_seen": 0,
        "citation_edges_inserted": 0,
        "citation_edges_already_present": 0,
        "unresolved_references": 0,
        "duplicate_references_in_source": 0,
        "self_references_skipped": 0,
        "chronology_anomalies_preserved": 0,
        "chronology_anomaly_examples": [],
        "acquisition_records_quarantined": manifest.get("records_quarantined", 0),
        "limitations": [
            "The internal work ID is derived from the OpenAlex work ID and does not perform cross-provider entity resolution.",
            "References whose target is absent from the indexed works table are retained as unresolved identifiers, not fabricated citation edges.",
            "Provider-reported citation totals are stored separately from observed canonical edges.",
        ],
    }

    connection = psycopg.connect(database_url, row_factory=dict_row)
    try:
        with connection.transaction():
            # First publish all works and source identifiers. Citation targets can then
            # be resolved across every page in the release without holding it in memory.
            with connection.cursor() as cursor:
                for page_path in page_paths:
                    records = _read_records(page_path)
                    for work in records:
                        openalex_id = work["source_id"]
                        authors = work.get("authors") or []
                        topics = work.get("topics") or []
                        cursor.execute(
                            """
                            INSERT INTO works (
                                id, title, doi, abstract_text, publication_year, date_precision,
                                work_type, venue, authors, provider_cited_by_count,
                                open_access, is_retracted, full_text_available,
                                topics, source_coverage, updated_at
                            ) VALUES (
                                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now()
                            )
                            ON CONFLICT (id) DO UPDATE SET
                                title = EXCLUDED.title,
                                doi = EXCLUDED.doi,
                                abstract_text = EXCLUDED.abstract_text,
                                publication_year = EXCLUDED.publication_year,
                                date_precision = EXCLUDED.date_precision,
                                work_type = EXCLUDED.work_type,
                                venue = EXCLUDED.venue,
                                authors = EXCLUDED.authors,
                                provider_cited_by_count = EXCLUDED.provider_cited_by_count,
                                open_access = EXCLUDED.open_access,
                                is_retracted = EXCLUDED.is_retracted,
                                full_text_available = EXCLUDED.full_text_available,
                                topics = EXCLUDED.topics,
                                source_coverage = EXCLUDED.source_coverage,
                                updated_at = now()
                            """,
                            (
                                work["id"],
                                work.get("title") or "Untitled work",
                                (work.get("identifiers") or {}).get("doi"),
                                work.get("abstract"),
                                work.get("publication_year"),
                                "year" if work.get("publication_year") else "unknown",
                                work.get("type"),
                                work.get("venue"),
                                Jsonb(authors),
                                work.get("provider_cited_by_count"),
                                work.get("open_access"),
                                work.get("is_retracted"),
                                work.get("full_text_available"),
                                Jsonb(topics),
                                Jsonb({"OpenAlex": release_id}),
                            ),
                        )
                        cursor.execute(
                            """
                            INSERT INTO work_identifiers (
                                work_id, provider, identifier_type, identifier_value,
                                normalized_value, match_method, match_confidence,
                                resolution_status, source_release
                            ) VALUES (%s, 'OpenAlex', 'work', %s, %s, 'exact_provider_id', 1.0, 'resolved', %s)
                            ON CONFLICT (work_id, provider, identifier_type, normalized_value)
                            DO UPDATE SET identifier_value = EXCLUDED.identifier_value,
                                          source_release = EXCLUDED.source_release,
                                          retrieved_at = now()
                            """,
                            (
                                work["id"],
                                openalex_id,
                                _provider_id(openalex_id),
                                release_id,
                            ),
                        )
                        doi = (work.get("identifiers") or {}).get("doi")
                        if doi:
                            cursor.execute(
                                """
                                INSERT INTO work_identifiers (
                                    work_id, provider, identifier_type, identifier_value,
                                    normalized_value, match_method, resolution_status, source_release
                                ) VALUES (%s, 'OpenAlex', 'doi', %s, %s, 'provider_claimed_mapping', 'candidate', %s)
                                ON CONFLICT (work_id, provider, identifier_type, normalized_value)
                                DO UPDATE SET identifier_value = EXCLUDED.identifier_value,
                                              source_release = EXCLUDED.source_release,
                                              retrieved_at = now()
                                """,
                                (work["id"], doi, doi.lower(), release_id),
                            )
                        identifiers = work.get("identifiers") or {}
                        for identifier_type in (
                            "pmid",
                            "pmc",
                            "arxiv",
                            "mag",
                            "acl",
                            "dblp",
                        ):
                            value = identifiers.get(identifier_type)
                            if not value:
                                continue
                            normalized = str(value).strip().lower()
                            cursor.execute(
                                """
                                INSERT INTO work_identifiers (
                                    work_id, provider, identifier_type, identifier_value,
                                    normalized_value, match_method, resolution_status, source_release
                                ) VALUES (%s, 'OpenAlex', %s, %s, %s, 'provider_claimed_mapping', 'candidate', %s)
                                ON CONFLICT (work_id, provider, identifier_type, normalized_value)
                                DO UPDATE SET identifier_value = EXCLUDED.identifier_value,
                                              source_release = EXCLUDED.source_release,
                                              retrieved_at = now()
                                """,
                                (
                                    work["id"],
                                    identifier_type,
                                    str(value),
                                    normalized,
                                    release_id,
                                ),
                            )
                        report["works_upserted"] += 1

            # Second pass resolves references against the complete indexed set.
            with connection.cursor() as cursor:
                for page_path in page_paths:
                    records = _read_records(page_path)
                    external_targets = sorted(
                        {
                            _provider_id(target)
                            for work in records
                            for target in work.get("referenced_source_ids", [])
                        }
                    )
                    target_rows: list[dict[str, Any]] = []
                    if external_targets:
                        target_rows = cursor.execute(
                            """
                            SELECT normalized_value, work_id, publication_year
                            FROM work_identifiers
                            JOIN works ON works.id = work_identifiers.work_id
                            WHERE provider = 'OpenAlex'
                              AND identifier_type = 'work'
                              AND normalized_value = ANY(%s)
                            """,
                            (external_targets,),
                        ).fetchall()
                    targets_by_source_id = {
                        row["normalized_value"]: (
                            row["work_id"],
                            row["publication_year"],
                        )
                        for row in target_rows
                    }

                    edge_rows: list[tuple[str, str]] = []
                    source_rows: list[tuple[str, str, str]] = []
                    unresolved_rows: list[tuple[str, str, str, str]] = []
                    for work in records:
                        citing_id = work["id"]
                        refs = work.get("referenced_source_ids", [])
                        unique_refs = list(dict.fromkeys(refs))
                        report["duplicate_references_in_source"] += len(refs) - len(
                            unique_refs
                        )
                        report["references_seen"] += len(refs)
                        citing_year = work.get("publication_year")
                        for external_id in unique_refs:
                            target = targets_by_source_id.get(_provider_id(external_id))
                            if target is None:
                                unresolved_rows.append(
                                    (citing_id, "OpenAlex", external_id, release_id)
                                )
                                continue
                            cited_id, cited_year = target
                            if cited_id == citing_id:
                                report["self_references_skipped"] += 1
                                continue
                            edge_rows.append((citing_id, cited_id))
                            source_rows.append((citing_id, cited_id, release_id))
                            if (
                                citing_year is not None
                                and cited_year is not None
                                and cited_year > citing_year
                            ):
                                report["chronology_anomalies_preserved"] += 1
                                if len(report["chronology_anomaly_examples"]) < 10:
                                    report["chronology_anomaly_examples"].append(
                                        {
                                            "citing_work_id": citing_id,
                                            "citing_year": citing_year,
                                            "cited_work_id": cited_id,
                                            "cited_year": cited_year,
                                        }
                                    )
                    if edge_rows:
                        cursor.executemany(
                            """
                            INSERT INTO citations (citing_work_id, cited_work_id)
                            VALUES (%s, %s) ON CONFLICT DO NOTHING
                            """,
                            edge_rows,
                        )
                        report["citation_edges_inserted"] += cursor.rowcount
                        report["citation_edges_already_present"] += (
                            len(edge_rows) - cursor.rowcount
                        )
                        cursor.executemany(
                            """
                            INSERT INTO citation_sources (
                                citing_work_id, cited_work_id, provider, source_release
                            ) VALUES (%s, %s, 'OpenAlex', %s) ON CONFLICT DO NOTHING
                            """,
                            source_rows,
                        )
                    if unresolved_rows:
                        cursor.executemany(
                            """
                            INSERT INTO unresolved_references (
                                citing_work_id, provider, external_identifier, source_release, reason
                            ) VALUES (%s, %s, %s, %s, 'target_not_in_indexed_works')
                            ON CONFLICT DO NOTHING
                            """,
                            unresolved_rows,
                        )
                        report["unresolved_references"] += cursor.rowcount

            manifest_with_report = {**manifest, "publish_report": report}
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO dataset_releases (
                        id, source, source_release, retrieved_at, published_at, manifest
                    ) VALUES (%s, 'OpenAlex', %s, %s, now(), %s)
                    ON CONFLICT (id) DO UPDATE SET
                        retrieved_at = EXCLUDED.retrieved_at,
                        published_at = now(),
                        manifest = EXCLUDED.manifest
                    """,
                    (
                        release_id,
                        str(
                            manifest.get(
                                "source_release", "API response at acquisition time"
                            )
                        ),
                        datetime.fromisoformat(manifest["retrieved_at_completed"]),
                        Jsonb(manifest_with_report),
                    ),
                )

        return report
    finally:
        connection.close()


def publish_semanticscholar_release(
    input_dir: Path, database_url: str
) -> dict[str, Any]:
    """Publish Semantic Scholar observations using only Semantic Scholar source IDs."""
    manifest_path = input_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No acquisition manifest found at {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("source") not in (
        "Semantic Scholar Academic Graph API",
        "Semantic Scholar Academic Graph Dataset",
    ):
        raise ValueError("The release manifest is not a Semantic Scholar acquisition.")
    if not manifest.get("complete") or not manifest.get("dataset_release_id"):
        raise ValueError("Only a completed Semantic Scholar release can be published.")
    papers = _read_records(input_dir / "normalized-papers.jsonl")
    relations = _read_records(input_dir / "relationships.jsonl")
    release_id = manifest["dataset_release_id"]
    report = {
        "dataset_release_id": release_id,
        "source": "Semantic Scholar",
        "works_upserted": 0,
        "references_seen": 0,
        "citation_edges_inserted": 0,
        "citation_edges_already_present": 0,
        "unresolved_references": 0,
        "duplicate_references_in_source": 0,
        "self_references_skipped": 0,
        "chronology_anomalies_preserved": 0,
        "chronology_anomaly_examples": [],
        "contexts_inserted": 0,
        "limitations": [
            "Semantic Scholar work IDs remain source scoped; this publisher does not merge them with OpenAlex identities.",
            "Only provider-reported relationship observations are published.",
        ],
    }
    connection = psycopg.connect(database_url, row_factory=dict_row)
    try:
        with connection.transaction():
            with connection.cursor() as cursor:
                for work in papers:
                    identifiers = work.get("identifiers") or {}
                    cursor.execute(
                        """
                        INSERT INTO works (id, title, doi, abstract_text, publication_year, publication_date,
                          date_precision, venue, authors, provider_cited_by_count, topics, source_coverage, updated_at)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now())
                        ON CONFLICT (id) DO UPDATE SET updated_at=now()
                    """,
                        (
                            work["id"],
                            work.get("title") or "Untitled work",
                            identifiers.get("doi"),
                            work.get("abstract"),
                            work.get("publication_year"),
                            work.get("publication_date"),
                            "day"
                            if work.get("publication_date")
                            else (
                                "year" if work.get("publication_year") else "unknown"
                            ),
                            work.get("venue"),
                            Jsonb(work.get("authors") or []),
                            work.get("provider_cited_by_count"),
                            Jsonb(work.get("topics") or []),
                            Jsonb(
                                {
                                    "Semantic Scholar": {
                                        "release": release_id,
                                        "field_availability": work.get(
                                            "field_availability", {}
                                        ),
                                    }
                                }
                            ),
                        ),
                    )
                    for id_type, value in (
                        ("paper", identifiers.get("semantic_scholar")),
                        ("doi", identifiers.get("doi")),
                        ("arxiv", identifiers.get("arxiv")),
                        ("pmid", identifiers.get("pmid")),
                        ("pmc", identifiers.get("pmc")),
                        ("mag", identifiers.get("mag")),
                        ("acl", identifiers.get("acl")),
                        ("dblp", identifiers.get("dblp")),
                        ("corpus_id", identifiers.get("corpus_id")),
                    ):
                        if not value:
                            continue
                        cursor.execute(
                            """
                          INSERT INTO work_identifiers (work_id,provider,identifier_type,identifier_value,normalized_value,
                            match_method,resolution_status,source_release)
                          VALUES (%s,'Semantic Scholar',%s,%s,%s,'provider_claimed_mapping',%s,%s)
                          ON CONFLICT (work_id,provider,identifier_type,normalized_value) DO UPDATE SET
                            identifier_value=EXCLUDED.identifier_value, source_release=EXCLUDED.source_release, retrieved_at=now()
                        """,
                            (
                                work["id"],
                                id_type,
                                value,
                                value.lower(),
                                "resolved" if id_type == "paper" else "candidate",
                                release_id,
                            ),
                        )
                    report["works_upserted"] += 1
                rows = cursor.execute("""
                  SELECT wi.normalized_value, wi.work_id, w.publication_year
                  FROM work_identifiers wi JOIN works w ON w.id=wi.work_id
                  WHERE wi.provider='Semantic Scholar' AND wi.identifier_type='paper'
                """).fetchall()
                ids = {
                    row["normalized_value"].lower().removeprefix("s2:"): row["work_id"]
                    for row in rows
                }
                years = {row["work_id"]: row["publication_year"] for row in rows}
                seen_edges: set[tuple[str, str]] = set()
                for observation in relations:
                    report["references_seen"] += 1
                    paper_id, related_id = (
                        observation.get("paper_id"),
                        observation.get("related_paper_id"),
                    )
                    if observation.get("direction") == "references":
                        citing, cited, unresolved_owner, external = (
                            ids.get(paper_id.lower() if paper_id else None),
                            ids.get(related_id.lower() if related_id else None),
                            ids.get(paper_id.lower() if paper_id else None),
                            related_id,
                        )
                    else:
                        citing, cited, unresolved_owner, external = (
                            ids.get(related_id.lower() if related_id else None),
                            ids.get(paper_id.lower() if paper_id else None),
                            ids.get(related_id.lower() if related_id else None),
                            related_id,
                        )
                    if not citing or not cited:
                        if unresolved_owner and external:
                            cursor.execute(
                                """INSERT INTO unresolved_references (citing_work_id,provider,external_identifier,source_release,reason)
                              VALUES (%s,'Semantic Scholar',%s,%s,'target_not_in_indexed_works') ON CONFLICT DO NOTHING""",
                                (unresolved_owner, external, release_id),
                            )
                            report["unresolved_references"] += cursor.rowcount
                        continue
                    if not _track_semanticscholar_relationship(
                        report, seen_edges, citing, cited, years
                    ):
                        continue
                    cursor.execute(
                        "INSERT INTO citations (citing_work_id,cited_work_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                        (citing, cited),
                    )
                    report["citation_edges_inserted"] += cursor.rowcount
                    report["citation_edges_already_present"] += 1 - cursor.rowcount
                    cursor.execute(
                        """INSERT INTO citation_sources (citing_work_id,cited_work_id,provider,source_release,source_record_id,influential)
                      VALUES (%s,%s,'Semantic Scholar',%s,%s,%s) ON CONFLICT (citing_work_id,cited_work_id,provider,source_release)
                      DO UPDATE SET influential=EXCLUDED.influential""",
                        (
                            citing,
                            cited,
                            release_id,
                            paper_id,
                            observation.get("is_influential"),
                        ),
                    )
                    contexts = observation.get("contexts") or []
                    intents = observation.get("intents") or []
                    for index, context in enumerate(contexts):
                        cursor.execute(
                            """INSERT INTO citation_contexts (citing_work_id,cited_work_id,provider,context_text,citation_intent,
                          influential,source_release,license_note,retrieved_at,display_permitted)
                          SELECT %s,%s,'Semantic Scholar',%s,%s,%s,%s,%s,%s,%s
                          WHERE NOT EXISTS (SELECT 1 FROM citation_contexts WHERE
                            citing_work_id=%s AND cited_work_id=%s AND provider='Semantic Scholar'
                            AND context_text IS NOT DISTINCT FROM %s AND citation_intent IS NOT DISTINCT FROM %s
                            AND source_release=%s)""",
                            (
                                citing,
                                cited,
                                context,
                                intents[index] if index < len(intents) else None,
                                observation.get("is_influential"),
                                release_id,
                                manifest.get("data_license"),
                                datetime.fromisoformat(observation["retrieved_at"]),
                                bool(
                                    manifest.get(
                                        "citation_contexts_display_permitted", False
                                    )
                                ),
                                citing,
                                cited,
                                context,
                                intents[index] if index < len(intents) else None,
                                release_id,
                            ),
                        )
                        report["contexts_inserted"] += cursor.rowcount
            with connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO dataset_releases (id,source,source_release,retrieved_at,published_at,manifest)
                  VALUES (%s,'Semantic Scholar',%s,%s,now(),%s) ON CONFLICT (id) DO UPDATE SET
                  source_release=EXCLUDED.source_release,retrieved_at=EXCLUDED.retrieved_at,published_at=now(),manifest=EXCLUDED.manifest""",
                    (
                        release_id,
                        str(
                            manifest.get("source_release")
                            or "API records at retrieval time"
                        ),
                        datetime.fromisoformat(manifest["retrieved_at_completed"]),
                        Jsonb({**manifest, "publish_report": report}),
                    ),
                )
        return report
    finally:
        connection.close()


def write_publish_report(input_dir: Path, report: dict[str, Any]) -> Path:
    path = input_dir / "publish-report.json"
    temp_path = input_dir / ".publish-report.json.tmp"
    temp_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    os.replace(temp_path, path)
    return path
