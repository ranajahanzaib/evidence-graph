import asyncio

import httpx
import pytest

from evidencegraph_pipeline.openalex import ingest_openalex


def _work(work_id: str, title: str) -> dict[str, object]:
    return {
        "id": f"https://openalex.org/{work_id}",
        "title": title,
        "publication_year": 2024,
        "referenced_works": [],
    }


def _response(
    results: list[dict[str, object]], next_cursor: str | None
) -> httpx.Response:
    return httpx.Response(
        status_code=200,
        json={"meta": {"next_cursor": next_cursor, "count": 2}, "results": results},
        request=httpx.Request("GET", "https://api.openalex.org/works"),
    )


def test_keyless_acquisition_is_limited_to_one_page(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    with pytest.raises(ValueError, match="OPENALEX_API_KEY"):
        asyncio.run(
            ingest_openalex(
                query="citation networks",
                output=tmp_path / "release",
                max_records=3,
                per_page=2,
                request_delay=0,
                resume=False,
            )
        )


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_interrupted_acquisition_resumes_from_the_saved_cursor(
    monkeypatch, tmp_path
) -> None:
    monkeypatch.setenv("OPENALEX_API_KEY", "test-key")
    output = tmp_path / "release"
    calls = 0

    async def interrupted_fetch(_client, params):
        nonlocal calls
        calls += 1
        if params["cursor"] == "*":
            return _response(
                [_work("W1", "First paper"), _work("W2", "Second paper")], "cursor-2"
            )
        raise RuntimeError("simulated interruption")

    monkeypatch.setattr(
        "evidencegraph_pipeline.openalex._fetch_page", interrupted_fetch
    )
    with pytest.raises(RuntimeError, match="simulated interruption"):
        await ingest_openalex(
            query="citation networks",
            output=output,
            max_records=4,
            per_page=2,
            request_delay=0,
            resume=False,
        )
    assert calls == 2

    async def resume_fetch(_client, params):
        assert params["cursor"] == "cursor-2"
        return _response(
            [_work("W3", "Third paper"), _work("W4", "Fourth paper")], None
        )

    monkeypatch.setattr("evidencegraph_pipeline.openalex._fetch_page", resume_fetch)
    manifest = await ingest_openalex(
        query="citation networks",
        output=output,
        max_records=4,
        per_page=2,
        request_delay=0,
        resume=True,
    )

    assert manifest["complete"] is True
    assert manifest["records_received"] == 4
    assert manifest["records_normalized"] == 4
    assert len(manifest["pages"]) == 2
    assert (output / "normalized-000002.jsonl").is_file()
