from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evidencegraph_pipeline.retrieval_evaluation import (
    EVALUATOR_VERSION,
    MAX_QUERIES,
    MAX_RESULTS_PER_QUERY,
    SCHEMA_VERSION,
    _manifest,
    _read_jsonl,
    _sha256,
    _text,
    _timestamp,
    calculate_retrieval_metrics,
    parse_ks,
)
from evidencegraph_pipeline.training_overlap import assess_training_overlap

CITATION_DIRECTIONS = {"references", "citations"}


def _citation_run_input(
    path: Path,
) -> tuple[dict[str, Any], dict[str, list[str]], dict[str, str], str]:
    rows, digest = _read_jsonl(path)
    manifest, records = _manifest(rows, "citation retrieval run")
    direction = _text(manifest.get("citation_direction"), "citation_direction")
    if direction not in CITATION_DIRECTIONS:
        raise ValueError("citation_direction must be 'references' or 'citations'.")
    retrieval_config = manifest.get("retrieval_config")
    if not isinstance(retrieval_config, dict):
        raise TypeError("retrieval_config must be a JSON object.")
    normalized_manifest = {
        "schema_version": SCHEMA_VERSION,
        "run_id": _text(manifest.get("run_id"), "run_id"),
        "dataset_release_id": _text(
            manifest.get("dataset_release_id"), "dataset_release_id"
        ),
        "retrieval_method": _text(manifest.get("retrieval_method"), "retrieval_method"),
        "citation_direction": direction,
        "retrieval_config": retrieval_config,
        "retrieved_at": _timestamp(manifest.get("retrieved_at"), "retrieved_at"),
        "license_note": _text(manifest.get("license_note"), "license_note"),
    }
    rankings: dict[str, list[str]] = {}
    query_work_ids: dict[str, str] = {}
    for index, record in enumerate(records, start=2):
        if record.get("record_type") != "query":
            raise ValueError(f"Run record {index} must have record_type 'query'.")
        query_id = _text(record.get("query_id"), f"run record {index} query_id")
        if query_id in rankings:
            raise ValueError(
                f"Duplicate query_id in citation retrieval run: {query_id}."
            )
        query_work_id = _text(
            record.get("query_work_id"), f"run record {index} query_work_id"
        )
        work_ids = record.get("work_ids")
        if not isinstance(work_ids, list) or len(work_ids) > MAX_RESULTS_PER_QUERY:
            raise ValueError(
                f"Run record {index} work_ids must be a list of at most {MAX_RESULTS_PER_QUERY} IDs."
            )
        normalized_ids = [
            _text(work_id, f"run record {index} work ID") for work_id in work_ids
        ]
        if query_work_id in normalized_ids:
            raise ValueError(
                f"Run record {index} returns its query work as a neighbor."
            )
        if len(set(normalized_ids)) != len(normalized_ids):
            raise ValueError(f"Run record {index} contains duplicate work IDs.")
        rankings[query_id] = normalized_ids
        query_work_ids[query_id] = query_work_id
    if not rankings:
        raise ValueError("The citation retrieval run must contain at least one query.")
    if len(rankings) > MAX_QUERIES:
        raise ValueError(
            f"The citation retrieval run exceeds the {MAX_QUERIES} query limit."
        )
    if len(set(query_work_ids.values())) != len(query_work_ids):
        raise ValueError("The citation retrieval run repeats a query_work_id.")
    return normalized_manifest, rankings, query_work_ids, digest


def _citation_judgment_input(
    path: Path,
) -> tuple[
    dict[str, Any],
    dict[str, dict[str, int]],
    dict[str, str],
    dict[str, dict[str, list[str]]],
    str,
]:
    rows, digest = _read_jsonl(path)
    manifest, records = _manifest(rows, "citation judgment")
    direction = _text(manifest.get("citation_direction"), "judgment citation_direction")
    if direction not in CITATION_DIRECTIONS:
        raise ValueError(
            "Judgment citation_direction must be 'references' or 'citations'."
        )
    normalized_manifest = {
        "schema_version": SCHEMA_VERSION,
        "judgment_set_id": _text(manifest.get("judgment_set_id"), "judgment_set_id"),
        "dataset_release_id": _text(
            manifest.get("dataset_release_id"), "judgment dataset_release_id"
        ),
        "citation_direction": direction,
        "review_method": _text(manifest.get("review_method"), "review_method"),
        "retrieved_at": _timestamp(
            manifest.get("retrieved_at"), "judgment retrieved_at"
        ),
        "reviewed_at": _timestamp(manifest.get("reviewed_at"), "reviewed_at"),
        "license_note": _text(manifest.get("license_note"), "judgment license_note"),
    }
    judgments: dict[str, dict[str, int]] = {}
    query_work_ids: dict[str, str] = {}
    judgment_sources: dict[str, dict[str, list[str]]] = {}
    for index, record in enumerate(records, start=2):
        if record.get("record_type") != "query_judgments":
            raise ValueError(
                f"Judgment record {index} must have record_type 'query_judgments'."
            )
        query_id = _text(record.get("query_id"), f"judgment record {index} query_id")
        if query_id in judgments:
            raise ValueError(f"Duplicate query_id in citation judgments: {query_id}.")
        query_work_id = _text(
            record.get("query_work_id"), f"judgment record {index} query_work_id"
        )
        items = record.get("judgments")
        if not isinstance(items, list) or len(items) > MAX_RESULTS_PER_QUERY:
            raise ValueError(
                f"Judgment record {index} judgments must be a list of at most {MAX_RESULTS_PER_QUERY} items."
            )
        by_work: dict[str, int] = {}
        by_source: dict[str, list[str]] = {}
        for item in items:
            if not isinstance(item, dict):
                raise TypeError(f"Judgment record {index} items must be JSON objects.")
            work_id = _text(item.get("work_id"), f"judgment record {index} work_id")
            relevance = item.get("relevance")
            if (
                isinstance(relevance, bool)
                or not isinstance(relevance, int)
                or relevance not in (0, 1)
            ):
                raise ValueError(f"Citation relevance for {work_id} must be 0 or 1.")
            if work_id == query_work_id:
                raise ValueError(
                    f"Judgment record {index} cannot judge its query work as its own neighbor."
                )
            if work_id in by_work:
                raise ValueError(f"Judgment record {index} repeats work ID {work_id}.")
            source_ids = item.get("source_ids", [])
            if not isinstance(source_ids, list) or any(
                not isinstance(source_id, str) or not source_id.strip()
                for source_id in source_ids
            ):
                raise ValueError(
                    f"source_ids for {work_id} must be a list of non-empty strings."
                )
            by_work[work_id] = relevance
            by_source[work_id] = source_ids
        judgments[query_id] = by_work
        query_work_ids[query_id] = query_work_id
        judgment_sources[query_id] = by_source
    if not judgments:
        raise ValueError("The citation judgment file must contain at least one query.")
    if len(judgments) > MAX_QUERIES:
        raise ValueError(
            f"The citation judgment file exceeds the {MAX_QUERIES} query limit."
        )
    if len(set(query_work_ids.values())) != len(query_work_ids):
        raise ValueError("The citation judgment file repeats a query_work_id.")
    return normalized_manifest, judgments, query_work_ids, judgment_sources, digest


def evaluate_citation_retrieval(
    ranking_file: Path,
    judgment_file: Path,
    output_file: Path,
    *,
    ks: list[int] | None = None,
    training_file: Path | None = None,
    include_per_query: bool = False,
) -> dict[str, Any]:
    """Evaluate directed citation-neighbor rankings against reviewed edge labels."""
    ranking_file, judgment_file, output_file = map(
        Path, (ranking_file, judgment_file, output_file)
    )
    if output_file.exists():
        raise FileExistsError(f"Evaluation output already exists: {output_file}.")
    selected_ks = parse_ks(",".join(str(k) for k in ([1, 5, 10] if ks is None else ks)))
    run_manifest, rankings, run_query_work_ids, ranking_sha256 = _citation_run_input(
        ranking_file
    )
    (
        judgment_manifest,
        judgments,
        judgment_query_work_ids,
        judgment_sources,
        judgment_sha256,
    ) = _citation_judgment_input(judgment_file)
    if run_manifest["dataset_release_id"] != judgment_manifest["dataset_release_id"]:
        raise ValueError(
            "Citation run and judgments must use the same dataset_release_id."
        )
    if run_manifest["citation_direction"] != judgment_manifest["citation_direction"]:
        raise ValueError(
            "Citation run and judgments must use the same citation_direction."
        )
    if rankings.keys() != judgments.keys():
        missing = sorted(rankings.keys() - judgments.keys())
        extra = sorted(judgments.keys() - rankings.keys())
        raise ValueError(
            f"Query IDs must match between run and judgments; missing judgments={missing[:5]}, "
            f"missing run queries={extra[:5]}."
        )
    if run_query_work_ids != judgment_query_work_ids:
        raise ValueError("query_work_id values must match between run and judgments.")

    metrics = calculate_retrieval_metrics(
        rankings, judgments, selected_ks, include_per_query=include_per_query
    )
    training_overlap = assess_training_overlap(
        training_file, list(run_query_work_ids.values()), rankings
    )
    evaluation_inputs = {
        "rankingSha256": ranking_sha256,
        "judgmentSha256": judgment_sha256,
        "trainingInventorySha256": training_overlap["training_inventory_sha256"],
        "ks": selected_ks,
        "evaluatorVersion": EVALUATOR_VERSION,
    }
    if include_per_query:
        evaluation_inputs["includePerQuery"] = True
    evaluation_id = _sha256(
        json.dumps(
            evaluation_inputs,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    report = {
        "schema_version": SCHEMA_VERSION,
        "evaluation_id": evaluation_id,
        "evaluated_at": datetime.now(UTC).isoformat(),
        "evaluator_version": EVALUATOR_VERSION,
        "ranking_run": run_manifest,
        "judgment_set": judgment_manifest,
        "ranking_file_sha256": ranking_sha256,
        "judgment_file_sha256": judgment_sha256,
        "training_overlap": training_overlap,
        "judgment_source_ids": judgment_sources,
        "configuration": {
            "ks": selected_ks,
            "averaging": "macro mean across queries",
            "unjudged_results": "treated as no observed citation edge",
            "precision_denominator": "requested K, including unfilled result positions",
            "judgment_coverage_denominator": "returned result IDs at K, excluding unfilled positions",
            "relevance_grades": {
                "0": "no reviewed directed citation edge",
                "1": "reviewed directed citation edge",
            },
            **({"per_query_metrics": True} if include_per_query else {}),
        },
        "metrics": metrics,
        "limitations": [
            "Metrics apply only to supplied queries, rankings, reviewed edges, direction, and dataset release.",
            "Unjudged retrieved works are treated as no observed edge; incomplete judgments can bias the results.",
            "Judgment coverage measures how many returned work IDs have labels; it does not measure retrieval quality.",
            "Recall and nDCG exclude queries with no positive judgments and report their denominator explicitly.",
            "The evaluator does not infer reverse citation edges.",
            "Without a supplied training inventory, exact work-ID overlap is not assessed; exact IDs cannot detect version, title, text, or unlisted overlap.",
        ],
    }
    output_file.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output_file.name}.", suffix=".tmp", dir=output_file.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(
                report,
                stream,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
                allow_nan=False,
            )
            stream.write("\n")
        if output_file.exists():
            raise FileExistsError(f"Evaluation output already exists: {output_file}.")
        os.link(temporary_name, output_file)
    finally:
        Path(temporary_name).unlink(missing_ok=True)
    return report
