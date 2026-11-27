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


def _provider_id(value: str) -> str:
    return value.rstrip("/").lower()


def publish_openalex_release(input_dir: Path, database_url: str) -> dict[str, Any]:
    manifest_path = input_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No acquisition manifest found at {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("source") != "OpenAlex Works API":
        raise ValueError(
            "The release manifest is not an OpenAlex Works API acquisition."
        )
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


def write_publish_report(input_dir: Path, report: dict[str, Any]) -> Path:
    path = input_dir / "publish-report.json"
    temp_path = input_dir / ".publish-report.json.tmp"
    temp_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    os.replace(temp_path, path)
    return path
