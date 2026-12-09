CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE embedding_spaces (
    id text PRIMARY KEY CHECK (id ~ '^[0-9a-f]{64}$'),
    model_id text NOT NULL,
    model_revision text NOT NULL CHECK (model_revision ~ '^[0-9a-f]{40}$'),
    adapter_id text NOT NULL,
    adapter_revision text NOT NULL CHECK (adapter_revision ~ '^[0-9a-f]{40}$'),
    representation text NOT NULL,
    preprocessing jsonb NOT NULL,
    dimension integer NOT NULL CHECK (dimension > 0),
    model_license text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, dimension)
);

CREATE TABLE embedding_runs (
    id uuid PRIMARY KEY,
    dataset_release_id text NOT NULL REFERENCES dataset_releases(id),
    embedding_space_id text NOT NULL REFERENCES embedding_spaces(id),
    source_manifest_sha256 text NOT NULL CHECK (source_manifest_sha256 ~ '^[0-9a-f]{64}$'),
    source_artifact_sha256 text NOT NULL CHECK (source_artifact_sha256 ~ '^[0-9a-f]{64}$'),
    runtime_metadata jsonb NOT NULL,
    batch_size integer NOT NULL CHECK (batch_size BETWEEN 1 AND 512),
    processed_records bigint NOT NULL CHECK (processed_records >= 0),
    invalid_records bigint NOT NULL CHECK (invalid_records >= 0),
    elapsed_seconds double precision NOT NULL CHECK (elapsed_seconds >= 0),
    generated_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (id, embedding_space_id)
);

CREATE TABLE work_embeddings (
    work_id text NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    embedding_space_id text NOT NULL,
    dimension integer NOT NULL,
    embedding vector NOT NULL,
    dataset_release_id text NOT NULL REFERENCES dataset_releases(id),
    source_id text NOT NULL,
    source_retrieved_at timestamptz,
    source_license text NOT NULL,
    generation_run_id uuid NOT NULL,
    generated_at timestamptz NOT NULL,
    PRIMARY KEY (work_id, embedding_space_id),
    CHECK (vector_dims(embedding) = dimension),
    FOREIGN KEY (embedding_space_id, dimension)
        REFERENCES embedding_spaces(id, dimension),
    FOREIGN KEY (generation_run_id, embedding_space_id)
        REFERENCES embedding_runs(id, embedding_space_id)
);

CREATE INDEX work_embeddings_space_release_idx
    ON work_embeddings (embedding_space_id, dataset_release_id);
CREATE INDEX embedding_runs_release_idx
    ON embedding_runs (dataset_release_id, generated_at DESC);
