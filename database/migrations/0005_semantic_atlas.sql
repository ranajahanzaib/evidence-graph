CREATE TABLE semantic_atlas_projections (
    id text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{64}$'),
    dataset_release_id text NOT NULL REFERENCES dataset_releases(id),
    embedding_space_id text NOT NULL REFERENCES embedding_spaces(id),
    source_artifact_sha256 text NOT NULL CHECK (source_artifact_sha256 ~ '^[0-9a-f]{64}$'),
    method text NOT NULL CHECK (method = 'pca'),
    parameters jsonb NOT NULL,
    available_embeddings bigint NOT NULL CHECK (available_embeddings >= 0),
    projected_embeddings bigint NOT NULL CHECK (projected_embeddings >= 0),
    release_work_count bigint,
    generated_at timestamptz NOT NULL,
    UNIQUE (id, embedding_space_id)
);

CREATE INDEX semantic_atlas_release_generated_idx
    ON semantic_atlas_projections (dataset_release_id, generated_at DESC);

CREATE TABLE semantic_atlas_points (
    projection_id text NOT NULL REFERENCES semantic_atlas_projections(id) ON DELETE CASCADE,
    work_id text NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    x double precision NOT NULL,
    y double precision NOT NULL,
    PRIMARY KEY (projection_id, work_id),
    CHECK (x > '-Infinity'::float8 AND x < 'Infinity'::float8),
    CHECK (y > '-Infinity'::float8 AND y < 'Infinity'::float8)
);

CREATE INDEX semantic_atlas_points_work_idx
    ON semantic_atlas_points (work_id, projection_id);
