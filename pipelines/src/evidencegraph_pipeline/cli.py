from __future__ import annotations

# Typer options are intentionally constructed in function defaults for CLI metadata.
# ruff: noqa: B008
import asyncio
import json
import os
from pathlib import Path

import httpx
import typer
from rich.console import Console
from rich.table import Table

from evidencegraph_pipeline.citation_retrieval_evaluation import (
    evaluate_citation_retrieval,
)
from evidencegraph_pipeline.discovery_candidate_distances import (
    assess_discovery_candidate_distances,
)
from evidencegraph_pipeline.discovery_candidate_evaluation import (
    evaluate_discovery_candidates,
)
from evidencegraph_pipeline.embeddings import (
    generate_specter2_embeddings,
    publish_embeddings,
)
from evidencegraph_pipeline.graph_structure_evaluation import evaluate_graph_structure
from evidencegraph_pipeline.identity_evaluation import evaluate_identity_resolution
from evidencegraph_pipeline.identity_resolution import resolve_identity_releases
from evidencegraph_pipeline.metadata_adapters import lookup_metadata, write_observation
from evidencegraph_pipeline.openalex import ingest_openalex
from evidencegraph_pipeline.openalex_profile import ingest_openalex_profile
from evidencegraph_pipeline.openalex_snapshot import ingest_openalex_snapshot
from evidencegraph_pipeline.pes2o import ingest_pes2o_v3
from evidencegraph_pipeline.publishing import (
    publish_openalex_release,
    publish_semanticscholar_release,
    write_publish_report,
)
from evidencegraph_pipeline.query_embeddings import serve_query_embeddings
from evidencegraph_pipeline.retrieval_evaluation import (
    evaluate_semantic_retrieval,
    parse_ks,
)
from evidencegraph_pipeline.semantic_atlas import generate_semantic_atlas
from evidencegraph_pipeline.semanticscholar import (
    acquire_semanticscholar,
    import_semanticscholar_jsonl,
)

app = typer.Typer(
    no_args_is_help=True, help="EvidenceGraph data acquisition and validation tools"
)
console = Console()


@app.command("serve-query-embeddings")
def serve_query_embedding_service(
    host: str = typer.Option("127.0.0.1", help="Bind address for the query encoder."),
    port: int = typer.Option(8081, min=1, max=65535),
    device: str = typer.Option("auto", help="auto, cpu, cuda, or mps."),
) -> None:
    try:
        console.print(f"Query embedding endpoint: http://{host}:{port}/embed")
        serve_query_embeddings(host, port, device)
    except (ValueError, TypeError, RuntimeError, OSError) as error:
        console.print(f"[red]Query embedding service failed:[/red] {error}")
        raise typer.Exit(code=1) from error


@app.command("embed-specter2")
def embed_specter2(
    input_dir: Path = typer.Option(
        ..., "--input", exists=True, file_okay=False,
        help="Completed normalized OpenAlex release directory.",
    ),
    output: Path = typer.Option(..., "--output", "-o"),
    batch_size: int = typer.Option(16, min=1, max=512),
    max_tokens: int = typer.Option(512, min=8, max=512),
    device: str = typer.Option("auto", help="auto, cpu, cuda, or mps."),
    resume: bool = typer.Option(False),
    max_records: int | None = typer.Option(None, min=1),
) -> None:
    try:
        manifest = generate_specter2_embeddings(
            input_dir=input_dir,
            output_dir=output,
            batch_size=batch_size,
            max_tokens=max_tokens,
            device=device,
            resume=resume,
            max_records=max_records,
        )
    except (ValueError, TypeError, FileExistsError, FileNotFoundError, OSError, RuntimeError) as error:
        console.print(f"[red]Embedding generation failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(
        f"Embedded: {manifest['embedded_records']}; invalid: {manifest['invalid_records']}; "
        f"missing abstracts: {manifest['missing_abstracts']}; complete: {manifest['complete']}"
    )
    console.print(f"Embedding manifest: {output / 'manifest.json'}")


@app.command("publish-embeddings")
def publish_embedding_artifact(
    input_dir: Path = typer.Option(
        ..., "--input", exists=True, file_okay=False,
        help="Completed SPECTER2 embedding artifact directory.",
    ),
) -> None:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        console.print("[red]Publishing failed:[/red] set DATABASE_URL in the environment.")
        raise typer.Exit(code=1)
    try:
        report = publish_embeddings(input_dir, database_url)
    except Exception as error:
        console.print(f"[red]Embedding publication failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(
        f"Embedding space: {report['embedding_space_id']}; dimension: {report['dimension']}; "
        f"works published: {report['works_inserted']}"
    )
    console.print(f"Publication report: {input_dir / 'publish-report.json'}")


@app.command("project-semantic-atlas")
def project_semantic_atlas(
    release_id: str = typer.Option(..., "--release-id", help="Published dataset release ID."),
    embedding_space_id: str | None = typer.Option(
        None, "--embedding-space-id", help="Use this versioned embedding space; defaults to the latest run for the release."
    ),
    max_points: int = typer.Option(5000, min=2, max=10_000),
    seed: int = typer.Option(42, min=0, max=2_147_483_647),
) -> None:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        console.print("[red]Projection failed:[/red] set DATABASE_URL in the environment.")
        raise typer.Exit(code=1)
    try:
        report = generate_semantic_atlas(
            database_url,
            release_id,
            embedding_space_id=embedding_space_id,
            max_points=max_points,
            seed=seed,
        )
    except Exception as error:
        console.print(f"[red]Projection failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(
        f"Projection {report['projection_id']}; projected {report['projected_embeddings']} of "
        f"{report['available_embeddings']} available embeddings; missing in release: "
        f"{report['missing_embeddings'] if report['missing_embeddings'] is not None else 'unknown'}"
    )


@app.command("resolve-identities")
def resolve_identities(
    input_dirs: list[Path] = typer.Option(
        ...,
        "--input",
        exists=True,
        file_okay=False,
        help="Completed normalized release directory; repeat for each provider.",
    ),
    output: Path = typer.Option(
        ..., "--output", "-o", help="New identity-resolution artifact directory."
    ),
) -> None:
    try:
        manifest = resolve_identity_releases(input_dirs, output)
    except (
        ValueError,
        TypeError,
        FileExistsError,
        OSError,
        json.JSONDecodeError,
    ) as error:
        console.print(f"[red]Identity resolution failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    report = manifest["quality_report"]
    console.print(
        f"Source records: {report['source_records']}; exact links: {report['exact_resolved_pair_links']}; review candidates: {report['review_candidates']}; unresolved: {report['unresolved_records']}"
    )
    console.print(f"Identity report: {output / 'manifest.json'}")


@app.command("evaluate-identities")
def evaluate_identities(
    resolution_dir: Path = typer.Option(
        ..., "--resolution", exists=True, file_okay=False,
        help="Completed identity-resolution artifact directory.",
    ),
    labels: Path = typer.Option(
        ..., "--labels", exists=True, dir_okay=False,
        help="Reviewed pair-label JSONL file with a provenance manifest record.",
    ),
    output: Path = typer.Option(
        ..., "--output", "-o", help="New path for the versioned evaluation report."
    ),
) -> None:
    try:
        report = evaluate_identity_resolution(resolution_dir, labels, output)
    except (ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Identity evaluation failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    metrics = report["metrics"]
    console.print(
        f"Evaluation {report['evaluation_id']}; pairs: {metrics['pair_count']}; "
        f"precision: {metrics['precision']['value']}; recall: {metrics['recall']['value']}; "
        f"unresolved records: {metrics['unresolved_record_count']}/"
        f"{metrics['labeled_record_count']}"
    )
    console.print(f"Evaluation report: {output}")


@app.command("evaluate-semantic-retrieval")
def evaluate_semantic_retrieval_run(
    rankings: Path = typer.Option(
        ..., "--rankings", exists=True, dir_okay=False,
        help="Versioned semantic retrieval run JSONL file.",
    ),
    judgments: Path = typer.Option(
        ..., "--judgments", exists=True, dir_okay=False,
        help="Versioned reviewed relevance judgments JSONL file.",
    ),
    output: Path = typer.Option(
        ..., "--output", "-o", help="New path for the versioned evaluation report."
    ),
    ks: str = typer.Option("1,5,10", "--ks", help="Comma-separated cutoff ranks from 1 through 1000."),
    training_works: Path | None = typer.Option(
        None,
        "--training-works",
        exists=True,
        dir_okay=False,
        help="Optional provenance-bearing JSONL inventory of training work IDs.",
    ),
    include_per_query: bool = typer.Option(
        False,
        "--include-per-query",
        help="Include per-query metric details in the report.",
    ),
) -> None:
    try:
        report = evaluate_semantic_retrieval(
            rankings,
            judgments,
            output,
            ks=parse_ks(ks),
            training_file=training_works,
            include_per_query=include_per_query,
        )
    except (ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Semantic retrieval evaluation failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    metrics = report["metrics"]
    precision = metrics["precision_at_k"]
    console.print(
        f"Evaluation {report['evaluation_id']}; queries: {metrics['query_count']}; "
        f"MRR: {metrics['mean_reciprocal_rank']['value']}"
    )
    for k in report["configuration"]["ks"]:
        console.print(
            f"@{k}: precision={precision[str(k)]['value']}; "
            f"recall={metrics['recall_at_k'][str(k)]['value']}; "
            f"nDCG={metrics['ndcg_at_k'][str(k)]['value']}"
        )
    overlap = report["training_overlap"]
    if overlap["status"] == "assessed":
        returned = overlap["returned_work_overlap"]
        query = overlap["query_work_overlap"]
        query_summary = (
            f"{query['overlap_count']}/{query['identifier_count']}"
            if query["status"] == "assessed"
            else "not assessed"
        )
        console.print(
            f"Exact training overlap: query work IDs {query_summary}; "
            f"returned work IDs {returned['overlap_count']}/{returned['identifier_count']}"
        )
    else:
        console.print("Exact training overlap: not assessed (supply --training-works to check)")
    console.print(f"Evaluation report: {output}")


@app.command("evaluate-citation-retrieval")
def evaluate_citation_retrieval_run(
    rankings: Path = typer.Option(
        ..., "--rankings", exists=True, dir_okay=False,
        help="Versioned directed citation retrieval run JSONL file.",
    ),
    judgments: Path = typer.Option(
        ..., "--judgments", exists=True, dir_okay=False,
        help="Versioned reviewed directed citation judgment JSONL file.",
    ),
    output: Path = typer.Option(
        ..., "--output", "-o", help="New path for the versioned evaluation report."
    ),
    ks: str = typer.Option("1,5,10", "--ks", help="Comma-separated cutoff ranks from 1 through 1000."),
    training_works: Path | None = typer.Option(
        None,
        "--training-works",
        exists=True,
        dir_okay=False,
        help="Optional provenance-bearing JSONL inventory of training work IDs.",
    ),
    include_per_query: bool = typer.Option(
        False,
        "--include-per-query",
        help="Include per-query metric details in the report.",
    ),
) -> None:
    try:
        report = evaluate_citation_retrieval(
            rankings,
            judgments,
            output,
            ks=parse_ks(ks),
            training_file=training_works,
            include_per_query=include_per_query,
        )
    except (ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Citation retrieval evaluation failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    metrics = report["metrics"]
    console.print(
        f"Evaluation {report['evaluation_id']}; queries: {metrics['query_count']}; "
        f"MRR: {metrics['mean_reciprocal_rank']['value']}"
    )
    for k in report["configuration"]["ks"]:
        console.print(
            f"@{k}: precision={metrics['precision_at_k'][str(k)]['value']}; "
            f"recall={metrics['recall_at_k'][str(k)]['value']}; "
            f"nDCG={metrics['ndcg_at_k'][str(k)]['value']}"
        )
    overlap = report["training_overlap"]
    if overlap["status"] == "assessed":
        query = overlap["query_work_overlap"]
        console.print(
            f"Exact training overlap: query work IDs {query['overlap_count']}/"
            f"{query['identifier_count']}; returned work IDs "
            f"{overlap['returned_work_overlap']['overlap_count']}/"
            f"{overlap['returned_work_overlap']['identifier_count']}"
        )
    else:
        console.print("Exact training overlap: not assessed (supply --training-works to check)")
    console.print(f"Evaluation report: {output}")


@app.command("evaluate-discovery-candidates")
def evaluate_discovery_candidates_run(
    candidates: Path = typer.Option(
        ..., "--candidates", exists=True, dir_okay=False,
        help="Reviewed semantic-citation candidate JSONL file with a provenance manifest.",
    ),
    output: Path = typer.Option(
        ..., "--output", "-o", help="New path for the versioned evaluation report."
    ),
    include_candidate_details: bool = typer.Option(
        False,
        "--include-candidate-details",
        help="Include each validated candidate's source and review evidence in the report.",
    ),
) -> None:
    try:
        report = evaluate_discovery_candidates(
            candidates,
            output,
            include_candidate_details=include_candidate_details,
        )
    except (ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Discovery candidate evaluation failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    summary = report["summary"]
    console.print(
        f"Evaluation {report['evaluation_id']}; reviewed candidates: {summary['candidate_count']}; "
        f"unknown duplicate labels: {summary['duplicate_status'].get('unknown', 0)}; "
        f"unknown topical labels: {summary['topical_relation'].get('unknown', 0)}"
    )
    if include_candidate_details:
        console.print(
            f"Candidate evidence records included: {len(report['candidate_details'])}"
        )
    console.print(f"Evaluation report: {output}")


@app.command("assess-discovery-candidate-distances")
def assess_discovery_candidate_distances_run(
    candidates: Path = typer.Option(
        ...,
        "--candidates",
        exists=True,
        dir_okay=False,
        help="Versioned candidate-pair JSONL file with a declared graph scope.",
    ),
    edges: Path = typer.Option(
        ..., "--edges", exists=True, dir_okay=False,
        help="Versioned directed citation edge JSONL file.",
    ),
    output: Path = typer.Option(
        ..., "--output", "-o", help="New path for the versioned distance report."
    ),
    max_depth: int = typer.Option(6, min=1, max=32),
) -> None:
    try:
        report = assess_discovery_candidate_distances(
            candidates, edges, output, max_depth=max_depth
        )
    except (ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Candidate distance assessment failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(
        f"Evaluation {report['evaluation_id']}; candidates: "
        f"{report['summary']['candidate_count']}; graph distance statuses: "
        f"{report['summary']['graph_distance_status']}"
    )
    console.print(f"Evaluation report: {output}")


@app.command("evaluate-graph-structure")
def evaluate_graph_structure_run(
    edges: Path = typer.Option(
        ..., "--edges", exists=True, dir_okay=False,
        help="Versioned directed citation edge JSONL file.",
    ),
    expectations: Path = typer.Option(
        ..., "--expectations", exists=True, dir_okay=False,
        help="Versioned reviewed adjacency and path expectations JSONL file.",
    ),
    output: Path = typer.Option(
        ..., "--output", "-o", help="New path for the versioned evaluation report."
    ),
    fail_on_mismatch: bool = typer.Option(
        False,
        "--fail-on-mismatch",
        help="Exit with status 1 after writing the report when an assessed expectation fails.",
    ),
) -> None:
    try:
        report = evaluate_graph_structure(edges, expectations, output)
    except (ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Graph structure evaluation failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    metrics = report["metrics"]
    console.print(
        f"Evaluation {report['evaluation_id']}; adjacency: "
        f"{metrics['adjacency']['matched']}/{metrics['adjacency']['denominator']}; "
        f"paths: {metrics['paths']['matched']}/{metrics['paths']['denominator']}; "
        f"out-of-scope edges: {metrics['out_of_scope_edge_count']}"
    )
    console.print(f"Evaluation report: {output}")
    if fail_on_mismatch and (
        metrics["adjacency"]["matched"] < metrics["adjacency"]["denominator"]
        or metrics["paths"]["matched"] < metrics["paths"]["denominator"]
    ):
        console.print("[red]Graph structure evaluation found expectation mismatches.[/red]")
        raise typer.Exit(code=1)


@app.command("metadata-lookup")
def metadata_lookup(
    provider: str = typer.Option(
        ..., "--provider", help="crossref, datacite, pubmed, orcid, ror, unpaywall."
    ),
    identifier: str = typer.Option(
        ..., "--identifier", help="Source-specific DOI, PMID, ORCID iD, or ROR ID."
    ),
    output: Path = typer.Option(Path("data/raw/metadata-lookup"), "--output", "-o"),
    request_delay: float = typer.Option(0.2, min=0, max=60),
) -> None:
    try:
        observation = asyncio.run(
            lookup_metadata(provider, identifier, request_delay=request_delay)
        )
        manifest = write_observation(output, observation)
    except (httpx.HTTPError, ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Metadata lookup failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(f"Provider: {manifest['source']}; status: {manifest['status']}")
    console.print(f"Observation: {output / 'observation.json'}")
    console.print(f"Manifest: {output / 'manifest.json'}")
    if observation.error:
        console.print(f"[red]Provider error:[/red] {observation.error}")
        raise typer.Exit(code=1)


@app.command("openalex-profile")
def openalex_profile(
    profile: Path = typer.Option(..., "--profile", exists=True, readable=True),
    output: Path = typer.Option(Path("data/raw/openalex-profile"), "--output", "-o"),
    extend_from: Path | None = typer.Option(
        None, "--extend-from", exists=True, file_okay=False
    ),
) -> None:
    try:
        manifest = asyncio.run(
            ingest_openalex_profile(
                config_path=profile, output=output, extend_from=extend_from
            )
        )
    except (httpx.HTTPError, ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Acquisition failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(f"OpenAlex profile records: {manifest['records_normalized']}")
    console.print(f"Manifest: {output / 'manifest.json'}")


@app.command("openalex-snapshot")
def openalex_snapshot(
    output: Path = typer.Option(Path("data/raw/openalex-snapshot"), "--output", "-o"),
    manifest: Path | None = typer.Option(
        None, "--manifest", exists=True, readable=True
    ),
    file_offset: int = typer.Option(
        0, min=0, help="Zero-based offset in sorted works part files."
    ),
    max_files: int = typer.Option(1, min=1, max=10),
    reference_file_offset: int = typer.Option(0, min=0),
    max_reference_files: int = typer.Option(1, min=1, max=10),
    max_records: int = typer.Option(100, min=1, max=100_000),
    topic_id: list[str] = typer.Option(
        [], "--topic-id", help="Repeat for OpenAlex topic IDs."
    ),
    discipline_id: list[str] = typer.Option(
        [], "--discipline-id", help="Repeat for OpenAlex field IDs."
    ),
    from_year: int | None = typer.Option(None, min=1500, max=3000),
    to_year: int | None = typer.Option(None, min=1500, max=3000),
    seed_work: list[str] = typer.Option(
        [],
        "--seed-work",
        help="Repeat for OpenAlex work IDs; includes one-hop citation neighbors in the selected snapshot parts.",
    ),
    sample_seed: int | None = typer.Option(None, min=0, max=2_147_483_647),
    resume: bool = typer.Option(False),
) -> None:
    try:
        report = asyncio.run(
            ingest_openalex_snapshot(
                output=output,
                manifest_path=manifest,
                file_offset=file_offset,
                max_files=max_files,
                reference_file_offset=reference_file_offset,
                max_reference_files=max_reference_files,
                max_records=max_records,
                topic_ids=topic_id,
                discipline_ids=discipline_id,
                from_year=from_year,
                to_year=to_year,
                seed_works=seed_work,
                sample_seed=sample_seed,
                resume=resume,
            )
        )
    except (
        httpx.HTTPError,
        ValueError,
        TypeError,
        FileExistsError,
        OSError,
        json.JSONDecodeError,
    ) as error:
        console.print(f"[red]Snapshot acquisition failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(
        f"OpenAlex snapshot works: {report['records_normalized']}; references observed: {report['references_observed']}; files downloaded: {len(report['source_files']['works'])} work, {len(report['source_files']['references'])} reference"
    )
    console.print(f"Manifest: {output / 'manifest.json'}")


@app.command("semantic-scholar-search")
def semantic_scholar_search(
    query: str = typer.Option(
        ..., "--query", "-q", help="Semantic Scholar paper search query."
    ),
    output: Path = typer.Option(Path("data/raw/semantic-scholar"), "--output", "-o"),
    max_records: int = typer.Option(100, min=1),
    per_page: int = typer.Option(100, min=1, max=100),
    request_delay: float = typer.Option(1.0, min=0, max=60),
    resume: bool = typer.Option(False),
    permit_context_display: bool = typer.Option(
        False,
        "--permit-context-display",
        help="Record that applicable terms permit showing supplied citation passages.",
    ),
) -> None:
    try:
        manifest = asyncio.run(
            acquire_semanticscholar(
                query=query,
                output=output,
                max_records=max_records,
                per_page=per_page,
                request_delay=request_delay,
                resume=resume,
                display_contexts=permit_context_display,
            )
        )
    except (httpx.HTTPError, ValueError, TypeError, FileExistsError, OSError) as error:
        console.print(f"[red]Acquisition failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(
        f"Semantic Scholar records: {manifest['records_normalized']}; relationship observations: {manifest['relationship_observations']}"
    )
    console.print(f"Manifest: {output / 'manifest.json'}")


@app.command("semantic-scholar-import-jsonl")
def semantic_scholar_import_jsonl(
    source: Path = typer.Option(
        ...,
        "--source",
        exists=True,
        readable=True,
        help="Authorized dataset JSONL artifact.",
    ),
    source_release: str = typer.Option(
        ..., "--source-release", help="Immutable dataset release identifier."
    ),
    dataset_kind: str = typer.Option(
        "papers",
        "--dataset-kind",
        help="Semantic Scholar dataset artifact kind: papers or citations.",
    ),
    permit_context_display: bool = typer.Option(
        False,
        "--permit-context-display",
        help="Record that applicable terms permit showing supplied citation passages.",
    ),
    output: Path = typer.Option(..., "--output"),
) -> None:
    try:
        manifest = import_semanticscholar_jsonl(
            source,
            output,
            source_release=source_release,
            dataset_kind=dataset_kind,
            display_contexts=permit_context_display,
        )
    except (ValueError, TypeError, OSError) as error:
        console.print(f"[red]Import failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(
        f"Imported {manifest['records_received']} dataset records and {manifest['relationship_observations']} relationship observations."
    )


@app.command("publish-semantic-scholar")
def publish_semantic_scholar(input_dir: Path = typer.Option(..., "--input")) -> None:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        console.print(
            "[red]Publishing failed:[/red] set DATABASE_URL in the environment."
        )
        raise typer.Exit(code=1)
    try:
        report = publish_semanticscholar_release(input_dir, database_url)
        report_path = write_publish_report(input_dir, report)
    except Exception as error:
        console.print(f"[red]Publishing failed:[/red] {error}")
        raise typer.Exit(code=1) from error
    console.print(
        f"Works upserted: {report['works_upserted']}; citation edges inserted: {report['citation_edges_inserted']}; contexts inserted: {report['contexts_inserted']}"
    )
    console.print(f"Quality report: {report_path}")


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
