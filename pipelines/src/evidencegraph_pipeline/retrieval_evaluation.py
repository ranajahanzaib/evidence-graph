from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evidencegraph_pipeline.training_overlap import assess_training_overlap

EVALUATOR_VERSION = "1.1.0"
SCHEMA_VERSION = 1
MAX_QUERIES = 10_000
MAX_RESULTS_PER_QUERY = 10_000
MAX_K = 1_000


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_jsonl(path: Path) -> tuple[list[dict[str, Any]], str]:
    try:
        raw = path.read_bytes()
        lines = raw.decode("utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise ValueError(f"Could not read UTF-8 JSONL input {path}: {error}") from error
    rows: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}:{line_number} is not valid JSON.") from error
        if not isinstance(value, dict):
            raise TypeError(f"{path}:{line_number} must be a JSON object.")
        rows.append(value)
    return rows, _sha256(raw)


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string.")
    return value.strip()


def _timestamp(value: Any, field: str) -> str:
    value = _text(value, field)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{field} must be an ISO 8601 timestamp.") from error
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone.")
    return parsed.astimezone(UTC).isoformat()


def _manifest(rows: list[dict[str, Any]], record_type: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not rows:
        raise ValueError(f"The {record_type} file must begin with a manifest record.")
    manifest, records = rows[0], rows[1:]
    if manifest.get("record_type") != "manifest":
        raise ValueError("The first JSONL record must have record_type 'manifest'.")
    if manifest.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Unsupported schema_version; expected {SCHEMA_VERSION}.")
    return manifest, records


def _run_input(
    path: Path,
) -> tuple[dict[str, Any], dict[str, list[str]], dict[str, str], str]:
    rows, digest = _read_jsonl(path)
    manifest, records = _manifest(rows, "retrieval run")
    if manifest.get("retrieval_method") != "semantic_exact":
        raise ValueError("retrieval_method must be 'semantic_exact'.")
    space_id = _text(manifest.get("embedding_space_id"), "embedding_space_id")
    if not re.fullmatch(r"[0-9a-f]{64}", space_id):
        raise ValueError("embedding_space_id must be a lowercase SHA-256 identifier.")
    retrieval_config = manifest.get("retrieval_config")
    if not isinstance(retrieval_config, dict):
        raise TypeError("retrieval_config must be a JSON object.")
    normalized_manifest = {
        "schema_version": SCHEMA_VERSION,
        "run_id": _text(manifest.get("run_id"), "run_id"),
        "dataset_release_id": _text(manifest.get("dataset_release_id"), "dataset_release_id"),
        "retrieval_method": "semantic_exact",
        "embedding_space_id": space_id,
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
            raise ValueError(f"Duplicate query_id in retrieval run: {query_id}.")
        _text(record.get("query_text"), f"run record {index} query_text")
        if record.get("query_work_id") is not None:
            query_work_ids[query_id] = _text(
                record.get("query_work_id"), f"run record {index} query_work_id"
            )
        work_ids = record.get("work_ids")
        if not isinstance(work_ids, list) or len(work_ids) > MAX_RESULTS_PER_QUERY:
            raise ValueError(
                f"Run record {index} work_ids must be a list of at most {MAX_RESULTS_PER_QUERY} IDs."
            )
        normalized_ids = [_text(work_id, f"run record {index} work ID") for work_id in work_ids]
        if len(set(normalized_ids)) != len(normalized_ids):
            raise ValueError(f"Run record {index} contains duplicate work IDs.")
        rankings[query_id] = normalized_ids
    if not rankings:
        raise ValueError("The retrieval run must contain at least one query.")
    if len(rankings) > MAX_QUERIES:
        raise ValueError(f"The retrieval run exceeds the {MAX_QUERIES} query limit.")
    return normalized_manifest, rankings, query_work_ids, digest


def _judgment_input(
    path: Path,
) -> tuple[dict[str, Any], dict[str, dict[str, int]], str]:
    rows, digest = _read_jsonl(path)
    manifest, records = _manifest(rows, "judgment")
    normalized_manifest = {
        "schema_version": SCHEMA_VERSION,
        "judgment_set_id": _text(manifest.get("judgment_set_id"), "judgment_set_id"),
        "dataset_release_id": _text(manifest.get("dataset_release_id"), "dataset_release_id"),
        "review_method": _text(manifest.get("review_method"), "review_method"),
        "retrieved_at": _timestamp(manifest.get("retrieved_at"), "judgment retrieved_at"),
        "reviewed_at": _timestamp(manifest.get("reviewed_at"), "reviewed_at"),
        "license_note": _text(manifest.get("license_note"), "judgment license_note"),
    }
    judgments: dict[str, dict[str, int]] = {}
    for index, record in enumerate(records, start=2):
        if record.get("record_type") != "query_judgments":
            raise ValueError(f"Judgment record {index} must have record_type 'query_judgments'.")
        query_id = _text(record.get("query_id"), f"judgment record {index} query_id")
        if query_id in judgments:
            raise ValueError(f"Duplicate query_id in judgments: {query_id}.")
        items = record.get("judgments")
        if not isinstance(items, list):
            raise TypeError(f"Judgment record {index} judgments must be a list.")
        by_work: dict[str, int] = {}
        for item in items:
            if not isinstance(item, dict):
                raise TypeError(f"Judgment record {index} items must be JSON objects.")
            work_id = _text(item.get("work_id"), f"judgment record {index} work_id")
            relevance = item.get("relevance")
            if isinstance(relevance, bool) or not isinstance(relevance, int) or not 0 <= relevance <= 3:
                raise ValueError(f"Relevance for {work_id} must be an integer from 0 through 3.")
            if work_id in by_work:
                raise ValueError(f"Judgment record {index} repeats work ID {work_id}.")
            source_ids = item.get("source_ids", [])
            if (
                not isinstance(source_ids, list)
                or any(not isinstance(source_id, str) or not source_id.strip() for source_id in source_ids)
            ):
                raise ValueError(f"source_ids for {work_id} must be a list of non-empty strings.")
            by_work[work_id] = relevance
        judgments[query_id] = by_work
    if not judgments:
        raise ValueError("The judgment file must contain at least one query.")
    return normalized_manifest, judgments, digest


def _dcg(relevance: list[int]) -> float:
    return sum((2**grade - 1) / math.log2(rank + 2) for rank, grade in enumerate(relevance))


def _mean_metric(total: float, denominator: int, *, decimals: int = 12) -> dict[str, Any]:
    return {
        "value": round(total / denominator, decimals) if denominator else None,
        "sum_per_query": round(total, decimals),
        "denominator_queries": denominator,
    }


def calculate_retrieval_metrics(
    rankings: dict[str, list[str]],
    judgments: dict[str, dict[str, int]],
    selected_ks: list[int],
    *,
    include_per_query: bool = False,
) -> dict[str, Any]:
    """Calculate macro retrieval metrics for binary or graded judgments."""
    query_count = len(rankings)
    judged_relevant_queries = sum(
        any(grade > 0 for grade in judgments[query_id].values())
        for query_id in rankings
    )
    metrics: dict[str, Any] = {
        "query_count": query_count,
        "queries_with_relevant_judgments": judged_relevant_queries,
        "queries_without_relevant_judgments": query_count - judged_relevant_queries,
        "mean_reciprocal_rank": {},
        "precision_at_k": {},
        "recall_at_k": {},
        "ndcg_at_k": {},
        "judgment_coverage_at_k": {},
    }
    reciprocal_rank_sum = 0.0
    for query_id, work_ids in rankings.items():
        judged = judgments[query_id]
        first_relevant_rank = next(
            (rank for rank, work_id in enumerate(work_ids, start=1) if judged.get(work_id, 0) > 0),
            None,
        )
        if first_relevant_rank is not None:
            reciprocal_rank_sum += 1 / first_relevant_rank
    metrics["mean_reciprocal_rank"] = _mean_metric(reciprocal_rank_sum, query_count)

    if include_per_query:
        per_query: dict[str, Any] = {}
        for query_id in sorted(rankings):
            work_ids = rankings[query_id]
            judged = judgments[query_id]
            first_relevant_rank = next(
                (
                    rank
                    for rank, work_id in enumerate(work_ids, start=1)
                    if judged.get(work_id, 0) > 0
                ),
                None,
            )
            query_metrics: dict[str, Any] = {
                "mean_reciprocal_rank": (
                    {
                        "value": round(1 / first_relevant_rank, 12)
                        if first_relevant_rank is not None
                        else 0.0,
                        "first_relevant_rank": first_relevant_rank,
                        "denominator_queries": 1,
                    }
                ),
                "precision_at_k": {},
                "recall_at_k": {},
                "ndcg_at_k": {},
                "judgment_coverage_at_k": {},
            }
            relevant_grades = [grade for grade in judged.values() if grade > 0]
            for k in selected_ks:
                top = work_ids[:k]
                hits = sum(judged.get(work_id, 0) > 0 for work_id in top)
                judged_count = sum(work_id in judged for work_id in top)
                returned_count = len(top)
                actual_dcg = _dcg([judged.get(work_id, 0) for work_id in top])
                ideal_dcg = _dcg(sorted(judged.values(), reverse=True)[:k])
                query_metrics["precision_at_k"][str(k)] = {
                    "value": round(hits / k, 12),
                    "relevant_returned_count": hits,
                    "returned_result_count": returned_count,
                    "denominator_per_query": k,
                }
                query_metrics["recall_at_k"][str(k)] = {
                    "value": (
                        round(hits / len(relevant_grades), 12)
                        if relevant_grades
                        else None
                    ),
                    "relevant_retrieved_count": hits,
                    "relevant_judgment_count": len(relevant_grades),
                }
                query_metrics["ndcg_at_k"][str(k)] = {
                    "value": round(actual_dcg / ideal_dcg, 12)
                    if ideal_dcg > 0
                    else None,
                    "dcg": round(actual_dcg, 12),
                    "ideal_dcg": round(ideal_dcg, 12),
                }
                query_metrics["judgment_coverage_at_k"][str(k)] = {
                    "value": round(judged_count / returned_count, 12)
                    if returned_count
                    else None,
                    "judged_result_count": judged_count,
                    "returned_result_count": returned_count,
                }
            per_query[query_id] = query_metrics
        metrics["per_query"] = per_query

    for k in selected_ks:
        precision_sum = recall_sum = ndcg_sum = 0.0
        recall_queries = ndcg_queries = 0
        judged_result_count = returned_result_count = 0
        for query_id, work_ids in rankings.items():
            judged = judgments[query_id]
            top = work_ids[:k]
            hits = sum(judged.get(work_id, 0) > 0 for work_id in top)
            judged_result_count += sum(work_id in judged for work_id in top)
            returned_result_count += len(top)
            precision_sum += hits / k
            relevant_grades = [grade for grade in judged.values() if grade > 0]
            if relevant_grades:
                recall_sum += hits / len(relevant_grades)
                recall_queries += 1
                actual = [judged.get(work_id, 0) for work_id in top]
                ideal = sorted(judged.values(), reverse=True)[:k]
                ideal_dcg = _dcg(ideal)
                if ideal_dcg > 0:
                    ndcg_sum += _dcg(actual) / ideal_dcg
                    ndcg_queries += 1
        metrics["precision_at_k"][str(k)] = {
            **_mean_metric(precision_sum, query_count),
            "precision_denominator_per_query": k,
        }
        metrics["recall_at_k"][str(k)] = _mean_metric(recall_sum, recall_queries)
        metrics["ndcg_at_k"][str(k)] = _mean_metric(ndcg_sum, ndcg_queries)
        metrics["judgment_coverage_at_k"][str(k)] = {
            "value": (
                round(judged_result_count / returned_result_count, 12)
                if returned_result_count
                else None
            ),
            "judged_result_count": judged_result_count,
            "returned_result_count": returned_result_count,
        }
    return metrics


def parse_ks(value: str) -> list[int]:
    try:
        ks = [int(item.strip()) for item in value.split(",")]
    except ValueError as error:
        raise ValueError("K values must be comma-separated integers.") from error
    if not ks or any(k < 1 or k > MAX_K for k in ks) or len(set(ks)) != len(ks):
        raise ValueError(f"Provide unique K values from 1 through {MAX_K}.")
    return sorted(ks)


def evaluate_semantic_retrieval(
    ranking_file: Path,
    judgment_file: Path,
    output_file: Path,
    *,
    ks: list[int] | None = None,
    training_file: Path | None = None,
    include_per_query: bool = False,
) -> dict[str, Any]:
    """Evaluate semantic rankings against reviewed, graded relevance judgments."""
    ranking_file, judgment_file, output_file = map(Path, (ranking_file, judgment_file, output_file))
    if output_file.exists():
        raise FileExistsError(f"Evaluation output already exists: {output_file}.")
    selected_ks = parse_ks(",".join(str(k) for k in ([1, 5, 10] if ks is None else ks)))
    run_manifest, rankings, query_work_ids, ranking_sha256 = _run_input(ranking_file)
    judgment_manifest, judgments, judgment_sha256 = _judgment_input(judgment_file)
    if run_manifest["dataset_release_id"] != judgment_manifest["dataset_release_id"]:
        raise ValueError("Retrieval run and judgments must use the same dataset_release_id.")
    if rankings.keys() != judgments.keys():
        missing = sorted(rankings.keys() - judgments.keys())
        extra = sorted(judgments.keys() - rankings.keys())
        raise ValueError(
            f"Query IDs must match between run and judgments; missing judgments={missing[:5]}, "
            f"missing run queries={extra[:5]}."
        )

    metrics = calculate_retrieval_metrics(
        rankings, judgments, selected_ks, include_per_query=include_per_query
    )
    training_overlap = assess_training_overlap(
        training_file, list(query_work_ids.values()), rankings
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
        "configuration": {
            "ks": selected_ks,
            "averaging": "macro mean across queries",
            "unjudged_results": "treated as zero relevance",
            "precision_denominator": "requested K, including unfilled result positions",
            "judgment_coverage_denominator": "returned result IDs at K, excluding unfilled positions",
            "relevance_grades": {"0": "not relevant", "1": "low", "2": "medium", "3": "high"},
            **({"per_query_metrics": True} if include_per_query else {}),
        },
        "metrics": metrics,
        "limitations": [
            "Metrics apply only to supplied queries, rankings, judgments, and dataset release; they are not corpus-wide estimates.",
            "Unjudged retrieved works are treated as zero relevance; incomplete judgments can bias the results.",
            "Judgment coverage measures how many returned work IDs have labels; it does not measure relevance quality.",
            "Recall and nDCG exclude queries with no positive relevance judgments and report their denominator explicitly.",
            "Without a supplied training inventory, exact work-ID overlap is not assessed; exact IDs cannot detect version, title, text, or unlisted overlap.",
            "The evaluator does not claim results for citation retrieval or discovery candidates.",
        ],
    }
    output_file.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output_file.name}.", suffix=".tmp", dir=output_file.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            stream.write("\n")
        if output_file.exists():
            raise FileExistsError(f"Evaluation output already exists: {output_file}.")
        os.link(temporary_name, output_file)
    finally:
        Path(temporary_name).unlink(missing_ok=True)
    return report
