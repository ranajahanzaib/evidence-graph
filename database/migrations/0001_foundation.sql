CREATE TABLE dataset_releases (
    id text PRIMARY KEY,
    source text NOT NULL,
    source_release text,
    retrieved_at timestamptz NOT NULL,
    published_at timestamptz,
    manifest jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE works (
    id text PRIMARY KEY,
    title text NOT NULL,
    doi text,
    abstract_text text,
    publication_year integer CHECK (publication_year IS NULL OR publication_year BETWEEN 1000 AND 3000),
    publication_date date,
    date_precision text NOT NULL DEFAULT 'unknown' CHECK (date_precision IN ('day', 'month', 'year', 'unknown')),
    work_type text,
    venue text,
    language text,
    authors jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(authors) = 'array'),
    provider_cited_by_count bigint CHECK (provider_cited_by_count IS NULL OR provider_cited_by_count >= 0),
    open_access boolean,
    is_retracted boolean,
    full_text_available boolean,
    topics jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(topics) = 'array'),
    source_coverage jsonb NOT NULL DEFAULT '{}'::jsonb,
    search_document tsvector GENERATED ALWAYS AS (
        to_tsvector('simple', coalesce(title, '') || ' ' || coalesce(abstract_text, ''))
    ) STORED,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE work_identifiers (
    work_id text NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    provider text NOT NULL,
    identifier_type text NOT NULL,
    identifier_value text NOT NULL,
    normalized_value text NOT NULL,
    match_method text,
    match_confidence numeric(5, 4) CHECK (match_confidence IS NULL OR match_confidence BETWEEN 0 AND 1),
    resolution_status text NOT NULL DEFAULT 'resolved' CHECK (resolution_status IN ('resolved', 'candidate', 'unresolved', 'rejected')),
    source_release text,
    retrieved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (work_id, provider, identifier_type, normalized_value)
);

CREATE TABLE citations (
    citing_work_id text NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    cited_work_id text NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    resolution_status text NOT NULL DEFAULT 'resolved' CHECK (resolution_status IN ('resolved', 'unresolved', 'candidate')),
    CHECK (citing_work_id <> cited_work_id),
    PRIMARY KEY (citing_work_id, cited_work_id)
);

CREATE TABLE citation_sources (
    citing_work_id text NOT NULL,
    cited_work_id text NOT NULL,
    provider text NOT NULL,
    source_release text NOT NULL DEFAULT '',
    source_record_id text,
    influential boolean,
    discovered_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (citing_work_id, cited_work_id, provider, source_release),
    FOREIGN KEY (citing_work_id, cited_work_id)
        REFERENCES citations(citing_work_id, cited_work_id) ON DELETE CASCADE
);

CREATE TABLE citation_contexts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    citing_work_id text NOT NULL,
    cited_work_id text NOT NULL,
    provider text NOT NULL,
    context_text text,
    citation_intent text,
    influential boolean,
    source_release text,
    license_note text,
    retrieved_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (citing_work_id, cited_work_id)
        REFERENCES citations(citing_work_id, cited_work_id) ON DELETE CASCADE
);

CREATE TABLE unresolved_references (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    citing_work_id text NOT NULL REFERENCES works(id) ON DELETE CASCADE,
    provider text NOT NULL,
    external_identifier text NOT NULL,
    source_release text NOT NULL DEFAULT '',
    reason text NOT NULL,
    discovered_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (citing_work_id, provider, external_identifier, source_release)
);

CREATE INDEX works_search_document_idx ON works USING GIN (search_document);
CREATE INDEX works_doi_idx ON works (doi) WHERE doi IS NOT NULL;
CREATE INDEX works_year_idx ON works (publication_year DESC NULLS LAST);
CREATE INDEX works_cited_by_count_idx ON works (provider_cited_by_count DESC NULLS LAST);
CREATE INDEX works_type_year_idx ON works (work_type, publication_year DESC NULLS LAST);
CREATE INDEX work_identifiers_work_id_idx ON work_identifiers (work_id);
CREATE INDEX work_identifiers_lookup_idx ON work_identifiers (identifier_type, normalized_value);
CREATE INDEX citations_cited_work_idx ON citations (cited_work_id, citing_work_id);
CREATE INDEX citations_citing_work_idx ON citations (citing_work_id, cited_work_id);
CREATE INDEX citation_sources_provider_idx ON citation_sources (provider, source_release);
CREATE INDEX citation_contexts_edge_idx ON citation_contexts (citing_work_id, cited_work_id);
CREATE INDEX unresolved_references_citing_work_idx ON unresolved_references (citing_work_id);
CREATE INDEX unresolved_references_lookup_idx ON unresolved_references (provider, external_identifier);
