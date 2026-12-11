export interface IndexedWork {
  id: string;
  sourceId: string | null;
  doi: string | null;
  title: string;
  year: number | null;
  type: string | null;
  providerCitedByCount: number | null;
  authors: string[];
  authorEntities: Array<{ id: string | null; name: string }>;
  topics: string[];
  venue: string | null;
  openAccess: boolean | null;
  retracted: boolean | null;
  referencedWorks: string[];
  abstract: string | null;
}

export interface IndexedSearchResponse {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  total: number | null;
  retrieval: {
    requestedMode: "keyword" | "semantic" | "hybrid";
    usedMode: string;
    reason?: string;
    method: string;
    embeddingSpaceId?: string;
    evaluation?: { metric: string; k: number; value: number };
  };
  rankingEvidence: Array<{
    workId: string;
    keywordRank?: number;
    semanticRank?: number;
    keywordScore?: number;
    cosineSimilarity?: number;
    rrfScore?: number;
  }>;
  works: IndexedWork[];
}

export interface IndexedRelationshipResponse {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  total: number;
  availableCount: number;
  returnedCount: number;
  selectionStrategy: "work_id_ascending";
  works: IndexedWork[];
  nextCursor: string | null;
}

export interface IndexedCitationContext {
  citing_work_id: string;
  cited_work_id: string;
  provider: string;
  source_record_id: string | null;
  context_text: string | null;
  citation_intent: string | null;
  influential: boolean | null;
  source_release: string | null;
  license_note: string | null;
  retrieved_at: string;
}

export interface IndexedCitationContextResponse {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  total: number;
  contexts: IndexedCitationContext[];
}

export interface IndexedAtlasResponse {
  available: boolean;
  reason?: string;
  generatedAt?: string;
  projection?: {
    id: string;
    datasetReleaseId: string;
    embeddingSpaceId: string;
    modelId: string;
    modelRevision: string;
    adapterId: string;
    adapterRevision: string;
    representation: string;
    preprocessing: Record<string, unknown>;
    dimension: number;
    modelLicense: string;
    method: string;
    parameters: Record<string, unknown>;
    generatedAt: string;
    availableEmbeddings: number;
    projectedEmbeddings: number;
    releaseWorkCount: number | null;
    missingEmbeddingCount: number | null;
    coverage: number | null;
  };
  projections: Array<NonNullable<IndexedAtlasResponse["projection"]>>;
  sourceTopics?: string[];
  returnedPoints?: number;
  points?: Array<{
    workId: string;
    title: string;
    doi: string | null;
    year: number | null;
    type: string | null;
    sourceTopics: string[];
    x: number;
    y: number;
  }>;
}

export interface IndexedApiResult<T> {
  data: T;
  requestId: string | null;
}

async function requestJson<T>(
  url: string,
  signal: AbortSignal,
): Promise<IndexedApiResult<T>> {
  const response = await fetch(url, { signal, headers: { Accept: "application/json" } });
  if (!response.ok) throw new Error(`Indexed API returned HTTP ${response.status}.`);
  return {
    data: (await response.json()) as T,
    requestId: response.headers.get("x-request-id"),
  };
}

export function fetchIndexedSearch(
  apiBase: string,
  query: string,
  limit: number,
  options: {
    mode: "keyword" | "semantic" | "hybrid";
    publicationType: string;
    openAccess: string;
    hasAbstract: string;
    hasFullText: string;
    retracted: string;
    signal: AbortSignal;
  },
) {
  const url = new URL("/api/v1/search", apiBase);
  url.searchParams.set("q", query);
  url.searchParams.set("limit", String(limit));
  url.searchParams.set("mode", options.mode);
  if (options.publicationType) url.searchParams.set("publication_type", options.publicationType);
  for (const [source, target] of [["openAccess", "open_access"], ["hasAbstract", "has_abstract"], ["hasFullText", "has_full_text"], ["retracted", "retracted"]] as const) {
    const value = options[source];
    if (value === "true" || value === "false") url.searchParams.set(target, value);
  }
  return requestJson<IndexedSearchResponse>(url.toString(), options.signal);
}

export function fetchIndexedAtlas(
  apiBase: string,
  params: URLSearchParams,
  signal: AbortSignal,
) {
  const url = new URL("/api/v1/atlas", apiBase);
  params.forEach((value, key) => url.searchParams.set(key, value));
  return requestJson<IndexedAtlasResponse>(url.toString(), signal);
}

export function fetchIndexedRelationships(
  apiBase: string,
  workId: string,
  direction: "references" | "citations",
  limit: number,
  options: { offset?: number; cursor?: string; signal: AbortSignal },
) {
  const url = new URL(
    `/api/v1/works/${encodeURIComponent(workId)}/relationships`,
    apiBase,
  );
  url.searchParams.set("direction", direction);
  url.searchParams.set("limit", String(limit));
  if (options.cursor) url.searchParams.set("cursor", options.cursor);
  else if (options.offset !== undefined)
    url.searchParams.set("offset", String(options.offset));
  return requestJson<IndexedRelationshipResponse>(url.toString(), options.signal);
}

export function fetchIndexedCitationContexts(
  apiBase: string,
  workId: string,
  direction: "references" | "citations",
  limit: number,
  offset: number,
  signal: AbortSignal,
) {
  const url = new URL(
    `/api/v1/works/${encodeURIComponent(workId)}/citation-contexts`,
    apiBase,
  );
  url.searchParams.set("direction", direction);
  url.searchParams.set("limit", String(limit));
  url.searchParams.set("offset", String(offset));
  return requestJson<IndexedCitationContextResponse>(url.toString(), signal);
}

export interface IndexedObservatoryResponse {
  generatedAt: string;
  available: boolean;
  reason?: string;
  release?: { id: string; source: string; sourceRelease: string | null; retrievedAt: string; publishedAt: string | null };
  releases: Array<{ id: string; source: string; sourceRelease: string | null; retrievedAt: string; publishedAt: string | null }>;
  counts?: Record<string, number>;
  fieldCoverage?: Array<{ field: string; observed: number; missing: number; scope: number }>;
  byYear?: Array<{ value: string; works: number; fields: Record<string, number> }>;
  byPublicationType?: Array<{ value: string; works: number; fields: Record<string, number> }>;
  providerCoverage?: Array<{ provider: string | null; identifiers: number }>;
  metadataProviderCoverage?: { status: string; reason: string };
  identityResolution?: Array<{ status: string | null; identifiers: number }>;
  validation?: Record<string, unknown>;
  licensing?: Record<string, string | null>;
  embeddings?: { status: string; reason: string };
}

export function fetchIndexedObservatory(apiBase: string, releaseId: string | null, signal: AbortSignal) {
  const url = new URL("/api/v1/observatory", apiBase);
  if (releaseId) url.searchParams.set("release_id", releaseId);
  return requestJson<IndexedObservatoryResponse>(url.toString(), signal);
}

export interface IndexedCitationEvidenceResponse {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  workId: string;
  direction: "references" | "citations";
  total: number | null;
  edges: Array<{
    citing_work_id: string;
    cited_work_id: string;
    evidence: Array<{ provider: string; source_release: string; source_record_id: string | null; influential: boolean | null }>;
  }>;
  unresolvedTotal: number | null;
  unresolvedReferences: Array<{ provider: string; external_identifier: string; source_release: string; reason: string; discovered_at: string }>;
  sourceCoverage: Array<{
    release_id: string;
    source: string;
    source_release: string | null;
    retrieved_at: string;
    citation_edges: number;
    unresolved_references: number;
    report: Record<string, number | null>;
  }>;
}

export function fetchIndexedCitationEvidence(
  apiBase: string,
  workId: string,
  direction: "references" | "citations",
  limit: number,
  offset: number,
  signal: AbortSignal,
) {
  const url = new URL(
    `/api/v1/works/${encodeURIComponent(workId)}/citation-evidence`,
    apiBase,
  );
  url.searchParams.set("direction", direction);
  url.searchParams.set("limit", String(limit));
  url.searchParams.set("offset", String(offset));
  return requestJson<IndexedCitationEvidenceResponse>(url.toString(), signal);
}
