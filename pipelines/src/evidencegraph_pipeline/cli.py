from __future__ import annotations

# Typer options are intentionally constructed in function defaults for CLI metadata.
# ruff: noqa: B008
import asyncio
import os
from pathlib import Path

import httpx
import typer
from rich.console import Console
from rich.table import Table

from evidencegraph_pipeline.openalex import ingest_openalex
from evidencegraph_pipeline.pes2o import ingest_pes2o_v3
from evidencegraph_pipeline.publishing import (
    publish_openalex_release,
    write_publish_report,
)

app = typer.Typer(
    no_args_is_help=True, help="EvidenceGraph data acquisition and validation tools"
)
console = Console()


@app.command("openalex-search")
def openalex_search(
    query: str = typer.Option(
        ..., "--query", "-q", help="OpenAlex works search query."
    ),
    output: Path = typer.Option(
        Path("data/raw/openalex"),
        "--output",
        "-o",
        help="New or resumable output directory.",
    ),
    max_records: int = typer.Option(100, min=1, help="Maximum records to acquire."),
    per_page: int = typer.Option(100, min=1, max=100, help="Records per API request."),
    request_delay: float = typer.Option(
        0.2, min=0, max=60, help="Delay between API pages in seconds."
    ),
    resume: bool = typer.Option(
        False, help="Resume from the checkpoint in the output directory."
    ),
) -> None:
    try:
        manifest = asyncio.run(
            ingest_openalex(
                query=query,
                output=output,
                max_records=max_records,
                per_page=per_page,
                request_delay=request_delay,
                resume=resume,
            )
        )
    except (httpx.HTTPError, ValueError, TypeError, FileExistsError) as error:
        console.print(f"[red]Acquisition failed:[/red] {error}")
        raise typer.Exit(code=1) from error

    table = Table(title="OpenAlex acquisition")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Records received", str(manifest["records_received"]))
    table.add_row("Records normalized", str(manifest["records_normalized"]))
    table.add_row("Records quarantined", str(manifest["records_quarantined"]))
    table.add_row("Raw pages with SHA-256", str(len(manifest["pages"])))
    table.add_row("Complete", "yes" if manifest["complete"] else "no")
    console.print(table)
    console.print(f"Manifest: {output / 'manifest.json'}")


@app.command("publish-openalex")
def publish_openalex(
    input_dir: Path = typer.Option(
        ..., "--input", help="Completed OpenAlex acquisition directory."
    ),
) -> None:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        console.print(
            "[red]Publishing failed:[/red] set DATABASE_URL in the environment."
        )
        raise typer.Exit(code=1)
    try:
        report = publish_openalex_release(input_dir, database_url)
        report_path = write_publish_report(input_dir, report)
    except Exception as error:
        console.print(f"[red]Publishing failed:[/red] {error}")
        raise typer.Exit(code=1) from error

    table = Table(title="OpenAlex release publication")
    table.add_column("Measure")
    table.add_column("Count", justify="right")
    table.add_row("Works upserted", str(report["works_upserted"]))
    table.add_row("Citation edges inserted", str(report["citation_edges_inserted"]))
    table.add_row(
        "References unresolved in this index", str(report["unresolved_references"])
    )
    table.add_row("Self references skipped", str(report["self_references_skipped"]))
    table.add_row(
        "Chronology anomalies kept", str(report["chronology_anomalies_preserved"])
    )
    console.print(table)
    console.print(f"Quality report: {report_path}")


@app.command("pes2o-v3")
def pes2o_v3(
    output: Path = typer.Option(
        Path("data/raw/pes2o-v3"),
        "--output",
        "-o",
        help="New or resumable local acquisition directory.",
    ),
    max_records: int = typer.Option(
        100, min=1, max=1_000_000, help="Maximum source-order records to normalize."
    ),
    shard_index: int = typer.Option(
        0,
        min=0,
        help="Zero-based train shard number (one complete compressed shard is downloaded).",
    ),
    start_record: int = typer.Option(
        0, min=0, help="Number of records to skip within the selected shard."
    ),
    revision: str | None = typer.Option(
        None, help="Immutable 40-character dataset repository revision SHA."
    ),
    resume: bool = typer.Option(False, help="Resume a partial shard download."),
) -> None:
    try:
        manifest = ingest_pes2o_v3(
            output=output,
            max_records=max_records,
            shard_index=shard_index,
            start_record=start_record,
            revision=revision,
            resume=resume,
        )
    except (httpx.HTTPError, ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Acquisition failed:[/red] {error}")
        raise typer.Exit(code=1) from error

    table = Table(title="peS2o V3 acquisition")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    table.add_row("Source records read", str(manifest["records_received"]))
    table.add_row("Records normalized", str(manifest["records_normalized"]))
    table.add_row("Records quarantined", str(manifest["records_quarantined"]))
    table.add_row("Source revision", manifest["source_revision"][:12])
    table.add_row("Complete", "yes" if manifest["complete"] else "no")
    console.print(table)
    console.print(f"Manifest: {output / 'manifest.json'}")


def main() -> None:
    app()
