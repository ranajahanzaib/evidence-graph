CREATE INDEX work_embeddings_space_dimension_work_idx
    ON work_embeddings (embedding_space_id, dimension, work_id);

CREATE INDEX work_embeddings_cosine_hnsw_idx
    ON work_embeddings USING hnsw ((embedding::vector(768)) vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
