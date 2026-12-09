from __future__ import annotations

import hashlib
import json

import httpx
import pytest
import zstandard

from evidencegraph_pipeline.pes2o import (
    _download_shard,
    _normalize_shard,
    ingest_pes2o_v3,
    normalize_pes2o_record,
)


def _test_record(
    record_id: str = "test-s2-corpus-id", *, source: str = "pes2o/s2ag"
) -> dict[str, object]:
    """Synthetic structural fixture; it is not a peS2o research record."""
    return {
        "id": record_id,
        "source": source,
        "version": "v3-test-fixture",
        "added": "2024-01-02T03:04:05Z",
        "created": "2023-05-06T00:00:00Z",
        "text": "Synthetic test text only.",
        "metadata": {
            "year": 2023,
            "title": "Synthetic test title",
            "abstract": "Synthetic test abstract.",
            "external_ids": [{"source": "DOI", "id": "10.0000/test"}],
        },
    }


def _write_shard(path, records: list[dict[str, object]]) -> None:
    content = b"".join(json.dumps(record).encode("utf-8") + b"\n" for record in records)
    path.write_bytes(zstandard.ZstdCompressor().compress(content))


def test_normalizes_s2ag_fields_and_keeps_missing_document_license_unknown() -> None:
    normalized = normalize_pes2o_record(_test_record(), record_index=7)
    assert normalized["source_id"] == "test-s2-corpus-id"
    assert normalized["source_collection"] == "pes2o/s2ag"
    assert normalized["text_kind"] == "title_abstract"
    assert normalized["added"] == "2024-01-02T03:04:05Z"
    assert normalized["created"] == "2023-05-06T00:00:00Z"
    assert normalized["metadata"]["external_ids"][0]["id"] == "10.0000/test"
    assert normalized["document_license"] is None
    assert normalized["document_license_status"] == "not_provided_by_record"


def test_normalizes_s2orc_and_preserves_a_record_license() -> None:
    record = _test_record(source="pes2o/s2orc")
    record["license"] = "CC-BY-4.0"
    normalized = normalize_pes2o_record(record, record_index=1)
    assert normalized["text_kind"] == "full_text"
    assert normalized["document_license"] == "CC-BY-4.0"
    assert normalized["document_license_status"] == "provided"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"id": ""}, "Semantic Scholar Corpus ID"),
        ({"source": "unknown"}, "source must"),
        ({"version": "v2"}, "V3 variant"),
        ({"text": ""}, "text must"),
        ({"metadata": None}, "metadata must"),
    ],
)
def test_rejects_records_outside_the_observed_v3_shape(change, message) -> None:
    record = _test_record()
    record.update(change)
    with pytest.raises((TypeError, ValueError), match=message):
        normalize_pes2o_record(record, record_index=1)


def test_streams_a_bounded_selection_and_quarantines_invalid_records(tmp_path) -> None:
    shard = tmp_path / "test-shard.zst"
    _write_shard(
        shard,
        [
            _test_record("skip-this-record"),
            _test_record("selected-record"),
            {"id": "bad-record", "source": "pes2o/s2ag"},
            _test_record("not-read-after-limit"),
        ],
    )
    output = tmp_path / "release"
    output.mkdir()
    received, normalized, quarantined, skipped = _normalize_shard(
        shard, output=output, start_record=1, max_records=2
    )
    rows = [
        json.loads(line)
        for line in (output / "normalized.jsonl").read_text().splitlines()
    ]
    quarantine = [
        json.loads(line)
        for line in (output / "quarantine.jsonl").read_text().splitlines()
    ]
    assert (received, normalized, quarantined, skipped) == (2, 1, 1, 1)
    assert [row["source_id"] for row in rows] == ["selected-record"]
    assert quarantine[0]["source_id"] == "bad-record"


def test_download_resumes_from_existing_partial_file_and_checks_digest(
    tmp_path,
) -> None:
    complete = b"compressed-test-shard"
    prefix = complete[:8]
    shard = {
        "path": "data/v3/train-0000-of-0001.zst",
        "bytes": len(complete),
        "sha256": hashlib.sha256(complete).hexdigest(),
    }
    partial = tmp_path / "train-0000-of-0001.zst.part"
    partial.write_bytes(prefix)

    def serve(request: httpx.Request) -> httpx.Response:
        assert request.headers["range"] == f"bytes={len(prefix)}-"
        return httpx.Response(
            206,
            headers={
                "Content-Range": f"bytes {len(prefix)}-{len(complete) - 1}/{len(complete)}"
            },
            content=complete[len(prefix) :],
            request=request,
        )

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        result = _download_shard(
            client, revision="a" * 40, shard=shard, output=tmp_path
        )
    assert result.read_bytes() == complete
    assert not partial.exists()


def test_acquisition_records_release_provenance_and_separates_citations(
    monkeypatch, tmp_path
) -> None:
    shard_file = tmp_path / "fixture.zst"
    _write_shard(shard_file, [_test_record("record-one"), _test_record("record-two")])
    shard = {
        "index": 0,
        "count": 1,
        "path": "data/v3/train-0000-of-0001.zst",
        "bytes": shard_file.stat().st_size,
        "sha256": hashlib.sha256(shard_file.read_bytes()).hexdigest(),
    }

    def resolve(_client, _revision):
        return "a" * 40, [shard]

    def download(_client, *, revision, shard, output):
        destination = output / "train-0000-of-0001.zst"
        destination.write_bytes(shard_file.read_bytes())
        return destination

    monkeypatch.setattr(
        "evidencegraph_pipeline.pes2o._resolve_revision_and_shards", resolve
    )
    monkeypatch.setattr("evidencegraph_pipeline.pes2o._download_shard", download)
    manifest = ingest_pes2o_v3(output=tmp_path / "output", max_records=2)

    output = tmp_path / "output"
    rows = [
        json.loads(line)
        for line in (output / "normalized.jsonl").read_text().splitlines()
    ]
    assert manifest["complete"] is True
    assert manifest["source_revision"] == "a" * 40
    assert manifest["dataset_license_note"].startswith(
        "The dataset repository card declares ODC-BY"
    )
    assert manifest["records_normalized"] == 2
    assert [row["source_id"] for row in rows] == ["record-one", "record-two"]
    assert all(row["source_revision"] == "a" * 40 for row in rows)
    assert all(
        row["source_retrieved_at"] == manifest["retrieved_at_started"] for row in rows
    )
    assert all(
        "citations" not in row and "referenced_source_ids" not in row for row in rows
    )
    assert not (output / "checkpoint.json").exists()


def test_resume_requires_matching_saved_selection(tmp_path) -> None:
    output = tmp_path / "release"
    output.mkdir()
    (output / "checkpoint.json").write_text(
        json.dumps({"max_records": 10, "shard_index": 0, "start_record": 0})
    )
    with pytest.raises(ValueError, match="Resume settings differ"):
        ingest_pes2o_v3(output=output, max_records=11, resume=True)


def test_resume_rejects_a_different_repository_revision(tmp_path) -> None:
    output = tmp_path / "release"
    output.mkdir()
    (output / "checkpoint.json").write_text(
        json.dumps(
            {
                "max_records": 10,
                "shard_index": 0,
                "start_record": 0,
                "revision": "a" * 40,
                "retrieved_at_started": "2025-01-01T00:00:00+00:00",
            }
        )
    )
    with pytest.raises(ValueError, match="requested revision differs"):
        ingest_pes2o_v3(
            output=output,
            max_records=10,
            resume=True,
            revision="b" * 40,
        )
