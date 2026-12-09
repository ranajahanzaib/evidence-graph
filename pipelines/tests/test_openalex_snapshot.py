from __future__ import annotations

import gzip
import hashlib
import json
import shutil
from pathlib import Path

import httpx
import pytest

from evidencegraph_pipeline.openalex_snapshot import (
    _download_file,
    _matches,
    _selected_files,
    ingest_openalex_snapshot,
)


def _snapshot_work(
    work_id: str, year: int, *, topics: list[str], field: str, refs=()
) -> dict:
    return {
        "id": f"https://openalex.org/{work_id}",
        "title": f"Observed work {work_id}",
        "publication_year": year,
        "doi": None,
        "authorships": [],
        "topics": [{"id": value, "display_name": value} for value in topics],
        "primary_topic": {"id": topics[0] if topics else None, "field": {"id": field}},
        "referenced_works": list(refs),
    }


def _write_gzip(path: Path, rows: list[dict]) -> bytes:
    raw = b"".join(json.dumps(row).encode() + b"\n" for row in rows)
    compressed = gzip.compress(raw, mtime=0)
    path.write_bytes(compressed)
    return compressed


class _AsyncBody(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"-last"

    async def aclose(self) -> None:
        return None


def test_snapshot_manifest_selects_a_stable_bounded_file_range() -> None:
    manifest = {
        "entities": [
            {
                "entity": "works",
                "files": [
                    {
                        "url": "s3://openalex/data/jsonl/works/updated_date=2026-01-02/part_0000.gz"
                    },
                    {
                        "url": "s3://openalex/data/jsonl/works/updated_date=2026-01-01/part_0000.gz"
                    },
                ],
            }
        ]
    }

    selected = _selected_files(manifest, entity="works", offset=0, limit=1)

    assert selected[0]["url"].endswith("updated_date=2026-01-01/part_0000.gz")


def test_filters_use_snapshot_topic_field_and_year_ids() -> None:
    record = _snapshot_work("W1", 2024, topics=["T10"], field="F5")

    assert _matches(
        record,
        topic_ids={"T10"},
        discipline_ids={"F5"},
        from_year=2020,
        to_year=2024,
    )
    assert not _matches(
        record,
        topic_ids={"T11"},
        discipline_ids=set(),
        from_year=None,
        to_year=None,
    )


@pytest.mark.anyio
async def test_download_resumes_from_saved_range_and_etag(tmp_path) -> None:
    destination = tmp_path / "part.gz"
    partial = destination.with_suffix(".gz.part")
    partial.write_bytes(b"first")
    destination.with_suffix(".gz.download.json").write_text(
        json.dumps({"url": "https://openalex.s3.amazonaws.com/part.gz", "etag": '"v1"'})
    )

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Range"] == "bytes=5-"
        assert request.headers["If-Range"] == '"v1"'
        return httpx.Response(
            206,
            headers={"ETag": '"v1"', "Content-Range": "bytes 5-9/10"},
            stream=_AsyncBody(),
            request=request,
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await _download_file(
            client,
            "https://openalex.s3.amazonaws.com/part.gz",
            destination,
            expected_bytes=10,
        )

    assert destination.read_bytes() == b"first-last"
    assert result["bytes"] == 10
    assert result["sha256"] == hashlib.sha256(b"first-last").hexdigest()


@pytest.mark.anyio
async def test_snapshot_acquisition_resumes_transform_and_joins_references(
    monkeypatch, tmp_path
) -> None:
    source = tmp_path / "source"
    source.mkdir()
    works_path = source / "works.gz"
    refs_path = source / "refs.gz"
    works_bytes = _write_gzip(
        works_path,
        [
            _snapshot_work("W1", 2024, topics=["T10"], field="F5"),
            _snapshot_work("W2", 2023, topics=["T10"], field="F5"),
            _snapshot_work("W3", 2019, topics=["T11"], field="F6"),
        ],
    )
    refs_bytes = _write_gzip(
        refs_path,
        [
            {"id": "W1", "references": ["W2"]},
            {"id": "W3", "references": ["W1"]},
        ],
    )
    urls = {
        "https://openalex.s3.amazonaws.com/data/jsonl/works/updated_date=2026-01-01/part_0000.gz": works_path,
        "https://openalex.s3.amazonaws.com/data/jsonl/references/updated_date=2026-01-01/part_0000.gz": refs_path,
    }
    manifest_path = source / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "date": "2026-10-14",
                "entities": [
                    {
                        "entity": "works",
                        "files": [
                            {
                                "url": "s3://openalex/data/jsonl/works/updated_date=2026-01-01/part_0000.gz",
                                "meta": {
                                    "record_count": 3,
                                    "content_length": len(works_bytes),
                                },
                            }
                        ],
                    },
                    {
                        "entity": "references",
                        "files": [
                            {
                                "url": "s3://openalex/data/jsonl/references/updated_date=2026-01-01/part_0000.gz",
                                "meta": {
                                    "record_count": 2,
                                    "content_length": len(refs_bytes),
                                },
                            }
                        ],
                    },
                ],
            }
        )
    )
    original_transform = __import__(
        "evidencegraph_pipeline.openalex_snapshot", fromlist=["_transform_file"]
    )._transform_file
    calls = 0

    async def fake_download(_client, url, destination, expected_bytes):
        shutil.copyfile(urls[url], destination)
        return {
            "url": url,
            "bytes": destination.stat().st_size,
            "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
            "etag": '"fixture"',
        }

    def fail_after_commit(*args, **kwargs):
        nonlocal calls
        calls += 1
        result = original_transform(*args, **kwargs)
        if calls == 1:
            raise RuntimeError("simulated transformation interruption")
        return result

    monkeypatch.setattr(
        "evidencegraph_pipeline.openalex_snapshot._download_file", fake_download
    )
    monkeypatch.setattr(
        "evidencegraph_pipeline.openalex_snapshot._transform_file", fail_after_commit
    )
    output = tmp_path / "release"
    options = {
        "output": output,
        "manifest_path": manifest_path,
        "max_files": 1,
        "max_reference_files": 1,
        "max_records": 10,
        "topic_ids": ["T10"],
        "discipline_ids": ["F5"],
        "from_year": 2023,
        "to_year": 2024,
        "seed_works": ["W1"],
    }

    with pytest.raises(RuntimeError, match="simulated transformation interruption"):
        await ingest_openalex_snapshot(**options)

    monkeypatch.setattr(
        "evidencegraph_pipeline.openalex_snapshot._transform_file", original_transform
    )
    report = await ingest_openalex_snapshot(**options, resume=True)
    rows = [
        json.loads(line)
        for line in (output / "normalized-000001.jsonl").read_text().splitlines()
    ]

    assert report["records_normalized"] == 2
    assert report["references_observed"] == 2
    assert report["references_matched_to_selected_works"] == 1
    assert report["reference_records_received"] == 2
    assert report["reference_records_quarantined"] == 0
    assert {row["source_id"] for row in rows} == {
        "https://openalex.org/W1",
        "https://openalex.org/W2",
    }
    assert rows[0]["referenced_source_ids"] == ["https://openalex.org/W2"]

    sampled_outputs = []
    for index in (1, 2):
        sampled = await ingest_openalex_snapshot(
            **{
                **options,
                "output": tmp_path / f"sample-{index}",
                "max_records": 1,
                "seed_works": [],
                "sample_seed": 17,
            }
        )
        assert sampled["records_normalized"] == 1
        sampled_rows = [
            json.loads(line)
            for line in (tmp_path / f"sample-{index}" / "normalized-000001.jsonl")
            .read_text()
            .splitlines()
        ]
        sampled_outputs.append(sampled_rows[0]["source_id"])
    assert sampled_outputs[0] == sampled_outputs[1]

    with pytest.raises(ValueError, match="selection changed"):
        await ingest_openalex_snapshot(**{**options, "max_records": 11}, resume=True)
