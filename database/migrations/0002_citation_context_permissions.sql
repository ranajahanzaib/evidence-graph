ALTER TABLE citation_contexts
    ADD COLUMN display_permitted boolean NOT NULL DEFAULT false;

CREATE INDEX citation_contexts_permitted_edge_idx
    ON citation_contexts (citing_work_id, cited_work_id, retrieved_at DESC)
    WHERE display_permitted = true;
