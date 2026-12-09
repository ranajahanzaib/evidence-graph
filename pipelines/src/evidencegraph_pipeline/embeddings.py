from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

SPECTER2_MODEL = "allenai/specter2_base"
SPECTER2_MODEL_REVISION = "3447645e1def9117997203454fa4495937bfbd83"
SPECTER2_ADAPTER = "allenai/specter2"
SPECTER2_ADAPTER_REVISION = "2081559630a80fc5851d8f798a05ba81e9468089"
DOCUMENT_REPRESENTATION = "last_hidden_state[:,0,:]"
MODEL_LICENSE = "Apache-2.0"
SOURCE_LICENSE = "CC0 (OpenAlex)"


class Encoder(Protocol):
    dimension: int
    runtime: dict[str, Any]

    def encode(self, texts: list[str]) -> list[list[float]]: ...


class Specter2Encoder:
    def __init__(
        self,
        *,
        model_id: str,
        model_revision: str,
        adapter_id: str,
        adapter_revision: str,
        device_name: str,
        max_tokens: int,
    ) -> None:
        try:
            import torch
            from adapters import AutoAdapterModel
            from transformers import AutoTokenizer
        except ImportError as error:
            raise RuntimeError(
                "SPECTER2 support is optional. Install the pipeline 'embeddings' extra."
            ) from error

        self.torch = torch
        self.device = self._resolve_device(torch, device_name)
        self.tokenizer = AutoTokenizer.from_pretrained(
            model_id, revision=model_revision
        )
        self.model = AutoAdapterModel.from_pretrained(
            model_id, revision=model_revision
        )
        adapter_name = self.model.load_adapter(
            adapter_id,
            version=adapter_revision,
            source="hf",
            load_as="specter2_document",
        )
        self.model.set_active_adapters(adapter_name)
        self.model.to(self.device)
        self.model.eval()
        dimension = getattr(self.model.config, "hidden_size", None)
        if not isinstance(dimension, int) or dimension < 1:
            raise RuntimeError("The SPECTER2 configuration has no valid hidden_size.")
        self.dimension = dimension
        self.max_tokens = max_tokens
        self.runtime = {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "torch": torch.__version__,
            "transformers": __import__("transformers").__version__,
            "adapters": __import__("adapters").__version__,
            "device": str(self.device),
            "device_name": device_name,
        }

    @staticmethod
    def _resolve_device(torch: Any, name: str) -> Any:
        if name == "auto":
            if torch.cuda.is_available():
                name = "cuda"
            elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                name = "mps"
            else:
                name = "cpu"
        if name == "cuda" and not torch.cuda.is_available():
            raise ValueError("CUDA was requested but is unavailable.")
        if name == "mps" and not (
            getattr(torch.backends, "mps", None) and torch.backends.mps.is_available()
        ):
            raise ValueError("MPS was requested but is unavailable.")
        if name not in {"cpu", "cuda", "mps"}:
            raise ValueError("Device must be auto, cpu, cuda, or mps.")
        return torch.device(name)

    def encode(self, texts: list[str]) -> list[list[float]]:
        inputs = self.tokenizer(
            texts,
            padding=True,
            truncation=True,
            max_length=self.max_tokens,
            return_tensors="pt",
            return_token_type_ids=False,
        )
        inputs = {name: tensor.to(self.device) for name, tensor in inputs.items()}
        with self.torch.inference_mode():
            output = self.model(**inputs)
        return output.last_hidden_state[:, 0, :].detach().float().cpu().tolist()


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _source_artifact_digest(manifest_bytes: bytes, paths: list[Path]) -> str:
    files = []
    for path in paths:
        checksum = hashlib.sha256()
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                checksum.update(block)
        files.append({"name": path.name, "sha256": checksum.hexdigest()})
    artifact = {"manifest_sha256": _sha256(manifest_bytes), "files": files}
    return _sha256(json.dumps(artifact, sort_keys=True, separators=(",", ":")).encode())


def _write_json(path: Path, data: dict[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as destination:
        json.dump(data, destination, ensure_ascii=False, sort_keys=True)
        destination.write("\n")
        destination.flush()
        os.fsync(destination.fileno())
    os.replace(temporary, path)


def _source_files(input_dir: Path) -> tuple[dict[str, Any], bytes, list[Path]]:
    manifest_path = input_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"No acquisition manifest found at {manifest_path}")
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    if not isinstance(manifest, dict) or manifest.get("source") not in {
        "OpenAlex Works API",
        "OpenAlex Works Snapshot JSONL",
    }:
        raise ValueError("Embeddings require a normalized OpenAlex works release.")
    if manifest.get("complete") is not True:
        raise ValueError("Embeddings require a completed source release.")
    if not isinstance(manifest.get("dataset_release_id"), str):
        raise TypeError("The source manifest has no dataset release ID.")
    paths = sorted(input_dir.glob("normalized-*.jsonl"))
    if not paths:
        raise ValueError("The source release has no normalized JSON Lines files.")
    return manifest, manifest_bytes, paths


def _records(paths: list[Path]):
    for path in paths:
        with path.open(encoding="utf-8") as source:
            for line_number, line in enumerate(source, start=1):
                if not line.strip():
                    continue
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise TypeError(f"{path}:{line_number} is not a JSON object.")
                yield value


def _load_checkpoint(
    records_path: Path, space_id: str, dimension: int
) -> tuple[set[str], dict[str, int]]:
    completed: set[str] = set()
    counts = {"embedded_records": 0, "invalid_records": 0, "missing_abstracts": 0}
    if not records_path.exists():
        return completed, counts
    with records_path.open(encoding="utf-8") as source:
        for line_number, line in enumerate(source, start=1):
            try:
                record = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"Checkpoint line {line_number} is malformed.") from error
            if not isinstance(record, dict):
                raise TypeError(f"Checkpoint line {line_number} is not an object.")
            work_id = record.get("work_id")
            if not isinstance(work_id, str) or work_id in completed:
                raise ValueError(f"Checkpoint line {line_number} has a missing or duplicate work ID.")
            if record.get("embedding_space_id") != space_id:
                raise ValueError("Checkpoint contains a different embedding space.")
            if record.get("status") == "ok":
                vector = record.get("vector")
                if not isinstance(vector, list) or len(vector) != dimension or not any(vector) or not all(
                    isinstance(value, (int, float)) and math.isfinite(value)
                    for value in vector
                ):
                    raise ValueError(f"Checkpoint line {line_number} has an invalid vector.")
                counts["embedded_records"] += 1
                if not record.get("abstract_present"):
                    counts["missing_abstracts"] += 1
            elif record.get("status") == "invalid" and isinstance(record.get("reason"), str):
                counts["invalid_records"] += 1
            else:
                raise ValueError(f"Checkpoint line {line_number} has an invalid status.")
            completed.add(work_id)
    return completed, counts


def generate_specter2_embeddings(
    *,
    input_dir: Path,
    output_dir: Path,
    batch_size: int = 16,
    max_tokens: int = 512,
    device: str = "auto",
    model_id: str = SPECTER2_MODEL,
    model_revision: str = SPECTER2_MODEL_REVISION,
    adapter_id: str = SPECTER2_ADAPTER,
    adapter_revision: str = SPECTER2_ADAPTER_REVISION,
    resume: bool = False,
    max_records: int | None = None,
    encoder: Encoder | None = None,
) -> dict[str, Any]:
    if not 1 <= batch_size <= 512:
        raise ValueError("Batch size must be between 1 and 512.")
    if not 8 <= max_tokens <= 512:
        raise ValueError("Maximum token length must be between 8 and 512.")
    if max_records is not None and max_records < 1:
        raise ValueError("Maximum records must be positive.")
    for name, revision in (("model", model_revision), ("adapter", adapter_revision)):
        if len(revision) != 40 or any(character not in "0123456789abcdef" for character in revision.lower()):
            raise ValueError(f"The {name} revision must be an immutable 40-character commit SHA.")

    source_manifest, source_manifest_bytes, paths = _source_files(input_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    records_path = output_dir / "embeddings.jsonl"
    manifest_path = output_dir / "manifest.json"
    if not resume and (manifest_path.exists() or records_path.exists()):
        raise FileExistsError("Output already contains an embedding run; pass --resume.")

    model_backend = encoder or Specter2Encoder(
        model_id=model_id,
        model_revision=model_revision,
        adapter_id=adapter_id,
        adapter_revision=adapter_revision,
        device_name=device,
        max_tokens=max_tokens,
    )
    if not isinstance(model_backend.dimension, int) or model_backend.dimension < 1:
        raise ValueError("Model configuration supplied an invalid vector dimension.")
    if not isinstance(model_backend.runtime, dict):
        raise TypeError("Encoder runtime metadata must be an object.")

    preprocessing = {
        "input": "title + tokenizer separator + abstract",
        "missing_abstract": "title_only",
        "truncation": "tokenizer right truncation",
        "max_tokens": max_tokens,
        "tokenizer_padding": "longest in batch",
    }
    space = {
        "model_id": model_id,
        "model_revision": model_revision,
        "adapter_id": adapter_id,
        "adapter_revision": adapter_revision,
        "representation": DOCUMENT_REPRESENTATION,
        "preprocessing": preprocessing,
        "dimension": model_backend.dimension,
    }
    space_id = _sha256(json.dumps(space, sort_keys=True, separators=(",", ":")).encode())
    run_config = {
        "space_id": space_id,
        "runtime": model_backend.runtime,
        "device_option": device,
        "batch_size": batch_size,
    }
    run_config_id = _sha256(json.dumps(run_config, sort_keys=True, separators=(",", ":")).encode())
    manifest_digest = _sha256(source_manifest_bytes)
    input_digest = _source_artifact_digest(source_manifest_bytes, paths)

    if resume:
        if not manifest_path.is_file():
            raise FileNotFoundError("No embedding checkpoint found; start without --resume.")
        previous = json.loads(manifest_path.read_text(encoding="utf-8"))
        if previous.get("source_manifest_sha256") != manifest_digest:
            raise ValueError("Resume input does not match the checkpointed source manifest.")
        if previous.get("source_artifact_sha256") != input_digest:
            raise ValueError("Resume input does not match the checkpointed source release.")
        if previous.get("run_config_id") != run_config_id:
            raise ValueError("Resume configuration does not match the checkpointed model run.")
        completed, counts = _load_checkpoint(
            records_path, space_id, model_backend.dimension
        )
        elapsed_before = float(previous.get("elapsed_seconds", 0))
        created_at = previous.get("created_at", datetime.now(UTC).isoformat())
    else:
        completed = set()
        counts = {"embedded_records": 0, "invalid_records": 0, "missing_abstracts": 0}
        elapsed_before = 0.0
        created_at = datetime.now(UTC).isoformat()

    manifest: dict[str, Any] = {
        "format_version": 1,
        "status": "running",
        "source": source_manifest["source"],
        "dataset_release_id": source_manifest["dataset_release_id"],
        "source_retrieved_at": source_manifest.get("retrieved_at_completed")
        or source_manifest.get("retrieved_at"),
        "source_license": SOURCE_LICENSE,
        "source_manifest_sha256": manifest_digest,
        "source_artifact_sha256": input_digest,
        "embedding_space_id": space_id,
        "space": space,
        "model_license": MODEL_LICENSE,
        "runtime": model_backend.runtime,
        "device_option": device,
        "batch_size": batch_size,
        "run_config_id": run_config_id,
        **counts,
        "processed_records": len(completed),
        "elapsed_seconds": elapsed_before,
        "created_at": datetime.now(UTC).isoformat(),
        "numerical_reproducibility": (
            "Pinned model and adapter revisions; repeated CPU runs with the same "
            "inputs and settings are expected to match. Accelerator kernels may "
            "produce small floating-point differences across devices or runtimes."
        ),
    }
    manifest["created_at"] = created_at
    _write_json(manifest_path, manifest)
    started = time.monotonic()
    new_count = 0
    hit_record_limit = False
    pending: list[tuple[dict[str, Any], str | None, str | None]] = []

    def checkpoint(rows: list[tuple[dict[str, Any], str | None, str | None]]) -> None:
        if not rows:
            return
        texts = [text for _, text, _ in rows if text is not None]
        vectors = model_backend.encode(texts) if texts else []
        vector_index = 0
        output_rows: list[dict[str, Any]] = []
        for work, text, invalid_reason in rows:
            source_id = work.get("source_id")
            work_id = work.get("id")
            if invalid_reason:
                output_rows.append({
                    "work_id": work_id,
                    "source_id": source_id,
                    "dataset_release_id": source_manifest["dataset_release_id"],
                    "embedding_space_id": space_id,
                    "status": "invalid",
                    "reason": invalid_reason,
                })
                counts["invalid_records"] += 1
                continue
            vector = vectors[vector_index] if vector_index < len(vectors) else None
            vector_index += 1
            if (
                not isinstance(vector, list)
                or len(vector) != model_backend.dimension
                or not any(vector)
                or not all(isinstance(value, (int, float)) and math.isfinite(value) for value in vector)
            ):
                output_rows.append({
                    "work_id": work_id,
                    "source_id": source_id,
                    "dataset_release_id": source_manifest["dataset_release_id"],
                    "embedding_space_id": space_id,
                    "status": "invalid",
                    "reason": "Model output has an invalid dimension or non-finite values.",
                })
                counts["invalid_records"] += 1
                continue
            abstract = work.get("abstract")
            abstract_present = isinstance(abstract, str) and bool(abstract.strip())
            output_rows.append({
                "work_id": work_id,
                "source_id": source_id,
                "dataset_release_id": source_manifest["dataset_release_id"],
                "source_retrieved_at": source_manifest.get("retrieved_at"),
                "source_license": SOURCE_LICENSE,
                "model_license": MODEL_LICENSE,
                "embedding_space_id": space_id,
                "dimension": model_backend.dimension,
                "representation": DOCUMENT_REPRESENTATION,
                "abstract_present": abstract_present,
                "status": "ok",
                "vector": [float(value) for value in vector],
            })
            counts["embedded_records"] += 1
            if not abstract_present:
                counts["missing_abstracts"] += 1
        with records_path.open("a", encoding="utf-8") as destination:
            for row in output_rows:
                destination.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
                completed.add(row["work_id"])
            destination.flush()
            os.fsync(destination.fileno())
        manifest.update(counts)
        manifest["processed_records"] = len(completed)
        manifest["elapsed_seconds"] = elapsed_before + time.monotonic() - started
        manifest["status"] = "running"
        _write_json(manifest_path, manifest)

    for work in _records(paths):
        work_id = work.get("id")
        if not isinstance(work_id, str) or not work_id:
            raise ValueError("A normalized source record has no stable work ID.")
        source_id = work.get("source_id")
        if not isinstance(source_id, str) or not source_id:
            raise ValueError(f"Normalized work {work_id} has no source ID.")
        if work_id in completed:
            continue
        title = work.get("title")
        abstract = work.get("abstract")
        if not isinstance(title, str) or not title.strip():
            pending.append((work, None, "Missing title."))
        elif abstract is not None and not isinstance(abstract, str):
            pending.append((work, None, "Abstract is not text."))
        else:
            if isinstance(abstract, str) and abstract.strip():
                text = title.strip() + self_separator(model_backend) + abstract.strip()
            else:
                text = title.strip()
            pending.append((work, text, None))
        new_count += 1
        if len(pending) >= batch_size:
            checkpoint(pending)
            pending = []
        if max_records is not None and new_count >= max_records:
            hit_record_limit = True
            break
    checkpoint(pending)

    complete = not hit_record_limit
    manifest.update(counts)
    manifest["processed_records"] = len(completed)
    manifest["elapsed_seconds"] = elapsed_before + time.monotonic() - started
    manifest["complete"] = complete
    manifest["status"] = "complete" if complete else "partial"
    manifest["completed_at"] = datetime.now(UTC).isoformat()
    _write_json(manifest_path, manifest)
    return manifest


def self_separator(encoder: Encoder) -> str:
    tokenizer = getattr(encoder, "tokenizer", None)
    separator = getattr(tokenizer, "sep_token", None)
    if isinstance(separator, str) and separator:
        return separator
    return " [SEP] "


def publish_embeddings(input_dir: Path, database_url: str) -> dict[str, Any]:
    manifest_path = input_dir / "manifest.json"
    records_path = input_dir / "embeddings.jsonl"
    if not manifest_path.is_file() or not records_path.is_file():
        raise FileNotFoundError("Embedding artifact needs manifest.json and embeddings.jsonl.")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") != "complete" or manifest.get("complete") is not True:
        raise ValueError("Only a completed embedding artifact can be published.")
    try:
        from pgvector import Vector
        from pgvector.psycopg import register_vector
    except ImportError as error:
        raise RuntimeError("PostgreSQL publishing requires the pipeline 'embeddings' extra.") from error

    import psycopg
    from psycopg.types.json import Jsonb

    space = manifest["space"]
    dimension = manifest["dimension"]
    report = {
        "dataset_release_id": manifest["dataset_release_id"],
        "embedding_space_id": manifest["embedding_space_id"],
        "dimension": dimension,
        "works_inserted": 0,
        "invalid_records": manifest["invalid_records"],
        "published_at": datetime.now(UTC).isoformat(),
    }
    with psycopg.connect(database_url) as connection:
        register_vector(connection)
        with connection.transaction():
            connection.execute(
                """INSERT INTO embedding_spaces (
                    id, model_id, model_revision, adapter_id, adapter_revision,
                    representation, preprocessing, dimension, model_license
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO NOTHING""",
                (
                    manifest["embedding_space_id"], space["model_id"],
                    space["model_revision"], space["adapter_id"],
                    space["adapter_revision"], space["representation"],
                    Jsonb(space["preprocessing"]), dimension, manifest["model_license"],
                ),
            )
            stored_space = connection.execute(
                "SELECT model_id, model_revision, adapter_id, adapter_revision, representation, preprocessing, dimension FROM embedding_spaces WHERE id = %s",
                (manifest["embedding_space_id"],),
            ).fetchone()
            expected_space = (
                space["model_id"], space["model_revision"], space["adapter_id"],
                space["adapter_revision"], space["representation"],
                space["preprocessing"], dimension,
            )
            if not stored_space or tuple(stored_space) != expected_space:
                raise ValueError("Embedding space metadata conflicts with the database.")
            run_id = str(uuid4())
            connection.execute(
                """INSERT INTO embedding_runs (
                    id, dataset_release_id, embedding_space_id, source_manifest_sha256,
                    source_artifact_sha256, runtime_metadata, batch_size,
                    processed_records, invalid_records,
                    elapsed_seconds, generated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    run_id, manifest["dataset_release_id"], manifest["embedding_space_id"],
                    manifest["source_manifest_sha256"], manifest["source_artifact_sha256"],
                    Jsonb(manifest["runtime"]),
                    manifest["batch_size"], manifest["processed_records"],
                    manifest["invalid_records"], manifest["elapsed_seconds"],
                    manifest["completed_at"],
                ),
            )
            with records_path.open(encoding="utf-8") as source:
                for line_number, line in enumerate(source, start=1):
                    record = json.loads(line)
                    if record.get("status") != "ok":
                        continue
                    vector = record.get("vector")
                    if (
                        record.get("embedding_space_id") != manifest["embedding_space_id"]
                        or record.get("dimension") != dimension
                        or not isinstance(vector, list)
                        or len(vector) != dimension
                        or not any(vector)
                        or not all(isinstance(value, (int, float)) and math.isfinite(value) for value in vector)
                    ):
                        raise ValueError(f"Embedding artifact line {line_number} has invalid metadata or vector values.")
                    connection.execute(
                        """INSERT INTO work_embeddings (
                            work_id, embedding_space_id, dimension, embedding,
                            dataset_release_id, source_id, source_retrieved_at,
                            source_license, generation_run_id, generated_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (work_id, embedding_space_id) DO UPDATE SET
                            dimension = EXCLUDED.dimension,
                            embedding = EXCLUDED.embedding,
                            dataset_release_id = EXCLUDED.dataset_release_id,
                            source_id = EXCLUDED.source_id,
                            source_retrieved_at = EXCLUDED.source_retrieved_at,
                            source_license = EXCLUDED.source_license,
                            generation_run_id = EXCLUDED.generation_run_id,
                            generated_at = EXCLUDED.generated_at""",
                        (
                            record["work_id"], manifest["embedding_space_id"], dimension,
                            Vector(vector), record["dataset_release_id"], record["source_id"],
                            record.get("source_retrieved_at"), record["source_license"],
                            run_id, manifest["completed_at"],
                        ),
                    )
                    report["works_inserted"] += 1
    report_path = input_dir / "publish-report.json"
    _write_json(report_path, report)
    return report
