from __future__ import annotations

import hashlib
import json
import math
import platform
from datetime import UTC, datetime
from typing import Any


def _pca_coordinates(vectors: list[list[float]]) -> list[tuple[float, float]]:
    try:
        import numpy as np
    except ImportError as error:
        raise RuntimeError(
            "Atlas projection requires the pipeline's declared dependencies."
        ) from error

    values = np.asarray(vectors, dtype=np.float64)
    if values.ndim != 2 or values.shape[0] == 0 or values.shape[1] < 2:
        raise ValueError("Projection input must contain vectors with at least two dimensions.")
    if not np.isfinite(values).all():
        raise ValueError("Projection input contains non-finite values.")
    centered = values - values.mean(axis=0, keepdims=True)
    if values.shape[0] == 1:
        return [(0.0, 0.0)]

    _, _, right = np.linalg.svd(centered, full_matrices=False)
    components = right[:2].copy()
    # Canonicalize component signs so an identical input has stable axis orientation.
    for component in components:
        pivot = int(np.argmax(np.abs(component)))
        if component[pivot] < 0:
            component *= -1
    coordinates = centered @ components.T
    if coordinates.shape[1] == 1:
        coordinates = np.pad(coordinates, ((0, 0), (0, 1)))
    if not np.isfinite(coordinates).all():
        raise ValueError("PCA produced non-finite coordinates.")
    return [(float(point[0]), float(point[1])) for point in coordinates]


def generate_semantic_atlas(
    database_url: str,
    dataset_release_id: str,
    *,
    embedding_space_id: str | None = None,
    max_points: int = 5_000,
    seed: int = 42,
) -> dict[str, Any]:
    if not database_url.strip():
        raise ValueError("A PostgreSQL connection string is required.")
    if not 2 <= len(dataset_release_id) <= 256:
        raise ValueError("Dataset release identifiers must contain 2–256 characters.")
    if embedding_space_id is not None and (
        len(embedding_space_id) != 64
        or not all(character in "0123456789abcdef" for character in embedding_space_id)
    ):
        raise ValueError("Embedding space identifiers must be SHA-256 hex strings.")
    if not 2 <= max_points <= 10_000:
        raise ValueError("max_points must be between 2 and 10000.")
    if not 0 <= seed <= 2_147_483_647:
        raise ValueError("seed must be between 0 and 2147483647.")
    try:
        import numpy as np
        import psycopg
    except ImportError as error:
        raise RuntimeError(
            "Atlas projection requires the pipeline's declared dependencies."
        ) from error

    with psycopg.connect(database_url) as connection:
        run = connection.execute(
            """SELECT er.id, es.id, es.model_id, es.model_revision, es.adapter_id,
                      es.adapter_revision, es.representation, es.preprocessing,
                      es.dimension, es.model_license, er.source_artifact_sha256,
                      er.generated_at,
                      (SELECT count(*) FROM work_embeddings we
                       WHERE we.dataset_release_id=er.dataset_release_id
                         AND we.embedding_space_id=er.embedding_space_id
                         AND we.generation_run_id=er.id),
                      dr.manifest->>'records_normalized'
               FROM embedding_runs er
               JOIN embedding_spaces es ON es.id=er.embedding_space_id
               JOIN dataset_releases dr ON dr.id=er.dataset_release_id
               WHERE er.dataset_release_id=%s
                 AND (%s::text IS NULL OR es.id=%s)
               ORDER BY er.generated_at DESC, er.id DESC LIMIT 1""",
            (dataset_release_id, embedding_space_id, embedding_space_id),
        ).fetchone()
        if run is None:
            raise ValueError(
                "No published embedding run matches that dataset release and embedding space."
            )
        (
            run_id,
            selected_space_id,
            model_id,
            model_revision,
            adapter_id,
            adapter_revision,
            representation,
            preprocessing,
            dimension,
            model_license,
            artifact_sha256,
            run_generated_at,
            available_embeddings,
            normalized_count,
        ) = run
        source_records = connection.execute(
            """SELECT we.work_id, we.embedding::text
               FROM work_embeddings we JOIN works w ON w.id=we.work_id
               WHERE we.dataset_release_id=%s AND we.embedding_space_id=%s
                 AND we.generation_run_id=%s
               ORDER BY md5(we.work_id || %s), we.work_id LIMIT %s""",
            (dataset_release_id, selected_space_id, run_id, str(seed), max_points),
        ).fetchall()

    if not source_records:
        raise ValueError("The selected embedding run has no stored vectors to project.")
    work_ids = [record[0] for record in source_records]
    vectors = [
        np.fromstring(record[1].strip("[]"), dtype=np.float64, sep=",").tolist()
        for record in source_records
    ]
    if any(len(vector) != dimension for vector in vectors):
        raise ValueError("Stored vectors do not match the embedding-space dimension.")
    coordinates = _pca_coordinates(vectors)
    if len(coordinates) != len(source_records):
        raise RuntimeError("The projection did not return one point per selected work.")

    params = {
        "components": 2,
        "centering": "column mean",
        "coordinateMethod": "numpy.linalg.svd",
        "maxPoints": max_points,
        "selection": "md5(work_id + seed), then work_id",
        "seed": seed,
        "numpyVersion": np.__version__,
        "pythonVersion": platform.python_version(),
        "embeddingDimension": dimension,
    }
    projection_config = {
        "datasetReleaseId": dataset_release_id,
        "embeddingSpaceId": selected_space_id,
        "sourceArtifactSha256": artifact_sha256,
        "method": "pca",
        "parameters": params,
    }
    projection_id = hashlib.sha256(
        json.dumps(projection_config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    generated_at = datetime.now(UTC)
    release_work_count = (
        int(normalized_count)
        if isinstance(normalized_count, str) and normalized_count.isdigit()
        else None
    )
    report = {
        "projection_id": projection_id,
        "dataset_release_id": dataset_release_id,
        "embedding_space_id": selected_space_id,
        "embedding_space": {
            "model_id": model_id,
            "model_revision": model_revision,
            "adapter_id": adapter_id,
            "adapter_revision": adapter_revision,
            "representation": representation,
            "preprocessing": preprocessing,
            "dimension": dimension,
            "model_license": model_license,
        },
        "source_artifact_sha256": artifact_sha256,
        "source_run_generated_at": run_generated_at.isoformat(),
        "method": "pca",
        "parameters": params,
        "available_embeddings": int(available_embeddings),
        "projected_embeddings": len(work_ids),
        "release_work_count": release_work_count,
        "missing_embeddings": (
            max(release_work_count - int(available_embeddings), 0)
            if release_work_count is not None
            else None
        ),
    }
    with psycopg.connect(database_url) as connection:
        from psycopg.types.json import Jsonb

        with connection.transaction():
            connection.execute(
                """INSERT INTO semantic_atlas_projections (
                     id, dataset_release_id, embedding_space_id,
                     source_artifact_sha256, method, parameters,
                     available_embeddings, projected_embeddings,
                     release_work_count, generated_at
                   ) VALUES (%s, %s, %s, %s, 'pca', %s, %s, %s, %s, %s)
                   ON CONFLICT (id) DO NOTHING""",
                (
                    projection_id,
                    dataset_release_id,
                    selected_space_id,
                    artifact_sha256,
                    Jsonb(params),
                    available_embeddings,
                    len(work_ids),
                    release_work_count,
                    generated_at,
                ),
            )
            connection.cursor().executemany(
                """INSERT INTO semantic_atlas_points (projection_id, work_id, x, y)
                   VALUES (%s, %s, %s, %s) ON CONFLICT (projection_id, work_id) DO NOTHING""",
                [
                    (projection_id, work_id, x, y)
                    for work_id, (x, y) in zip(work_ids, coordinates, strict=True)
                    if math.isfinite(x) and math.isfinite(y)
                ],
            )
    return report
