from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from evidencegraph_pipeline.publishing import publish_openalex_release

pytestmark = pytest.mark.integration
DATABASE_URL = os.environ.get("DATABASE_URL")


def _migrate() -> None:
    assert DATABASE_URL
    migration_dir = Path(__file__).resolve().parents[2] / "database" / "migrations"
    with psycopg.connect(DATABASE_URL) as connection:
        for migration_path in sorted(migration_dir.glob("*.sql")):
            with connection.cursor() as cursor:
                cursor.execute(migration_path.read_text(encoding="utf-8"))


def _work(source_id: str, work_id: str, references: list[str]) -> dict[str, object]:
    return {
        "id": work_id,
        "source": "OpenAlex",
        "source_id": source_id,
        "identifiers": {"openalex": source_id, "doi": None},
        "title": f"Fixture {work_id}",
        "abstract": None,
        "publication_year": 2020,
        "type": "article",
        "provider_cited_by_count": 1,
        "authors": [],
        "venue": None,
        "open_access": None,
        "is_retracted": None,
        "full_text_available": None,
        "topics": [],
        "referenced_source_ids": references,
    }


def _release(
    directory: Path,
    release_id: str,
    records: list[dict],
    *,
    source: str = "OpenAlex Works API",
) -> Path:
    directory.mkdir()
    manifest = {
        "source": source,
        "dataset_release_id": release_id,
        "retrieved_at_completed": datetime.now(UTC).isoformat(),
        "records_quarantined": 0,
        "complete": True,
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with (directory / "normalized-000001.jsonl").open("w", encoding="utf-8") as output:
        for record in records:
            output.write(json.dumps(record) + "\n")
    return directory


@pytest.mark.skipif(
    not DATABASE_URL, reason="DATABASE_URL must point to a disposable database"
)
def test_migrations_and_openalex_publish_are_transactional(tmp_path: Path) -> None:
    _migrate()
    with psycopg.connect(DATABASE_URL or "") as connection:
        assert connection.execute(
            "SELECT extname FROM pg_extension WHERE extname = 'vector'"
        ).fetchone() == ("vector",)
        assert connection.execute(
            "SELECT indexname FROM pg_indexes WHERE indexname = 'work_embeddings_cosine_hnsw_idx'"
        ).fetchone() == ("work_embeddings_cosine_hnsw_idx",)
    release = _release(
        tmp_path / "release",
        "integration-release",
        [
            _work(
                "https://openalex.org/W1",
                "fixture-work-1",
                [
                    "https://openalex.org/W2",
                    "https://openalex.org/W404",
                ],
            ),
            _work("https://openalex.org/W2", "fixture-work-2", []),
        ],
    )

    report = publish_openalex_release(release, DATABASE_URL or "")
    assert report["works_upserted"] == 2
    assert report["citation_edges_inserted"] == 1
    assert report["unresolved_references"] == 1

    snapshot_release = _release(
        tmp_path / "snapshot-release",
        "snapshot-integration-release",
        [
            _work(
                "https://openalex.org/W3",
                "snapshot-work-3",
                ["https://openalex.org/W2"],
            )
        ],
        source="OpenAlex Works Snapshot JSONL",
    )
    snapshot_report = publish_openalex_release(snapshot_release, DATABASE_URL or "")
    assert snapshot_report["works_upserted"] == 1
    assert snapshot_report["citation_edges_inserted"] == 1

    with psycopg.connect(DATABASE_URL) as connection:
        assert connection.execute("SELECT count(*) FROM works").fetchone()[0] == 3
        assert connection.execute("SELECT count(*) FROM citations").fetchone()[0] == 2
        assert (
            connection.execute("SELECT count(*) FROM citation_sources").fetchone()[0]
            == 2
        )
        assert (
            connection.execute("SELECT count(*) FROM unresolved_references").fetchone()[
                0
            ]
            == 1
        )
        assert (
            connection.execute(
                "SELECT count(*) FROM dataset_releases WHERE id='integration-release'"
            ).fetchone()[0]
            == 1
        )

    broken_release = _release(
        tmp_path / "broken-release",
        "rollback-release",
        [
            _work("https://openalex.org/W3", "rollback-work", []),
            {"title": "Invalid record after a valid insert"},
        ],
    )
    with pytest.raises(KeyError):
        publish_openalex_release(broken_release, DATABASE_URL or "")

    with psycopg.connect(DATABASE_URL) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM works WHERE id='rollback-work'"
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT count(*) FROM dataset_releases WHERE id='rollback-release'"
            ).fetchone()[0]
            == 0
        )
