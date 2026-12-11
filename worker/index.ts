import {
  fetchIndexedCitationContexts,
  fetchIndexedCitationEvidence,
  fetchIndexedAtlas,
  fetchIndexedObservatory,
  fetchIndexedRelationships,
  fetchIndexedSearch,
} from "./indexed-api";

interface Env {
  OPENALEX_API_KEY?: string;
  OPENALEX_MAILTO?: string;
  EVIDENCEGRAPH_API_URL?: string;
  ASSETS: { fetch(request: Request): Promise<Response> };
}

interface OpenAlexWork {
  id: string;
  doi: string | null;
  title: string | null;
  publication_year: number | null;
  type: string | null;
  cited_by_count: number | null;
  authorships?: Array<{
    author?: { id?: string | null; display_name?: string | null };
    institutions?: Array<{ id?: string | null; display_name?: string | null }>;
  }>;
  topics?: Array<{ id?: string | null; display_name?: string | null }>;
  primary_location?: {
    source?: { display_name?: string | null } | null;
  } | null;
  open_access?: { is_oa?: boolean | null } | null;
  is_retracted?: boolean | null;
  language?: string | null;
  has_abstract?: boolean | null;
  has_fulltext?: boolean | null;
  referenced_works?: string[];
  abstract_inverted_index?: Record<string, number[]> | null;
}

function json(body: unknown, status = 200, requestId?: string | null) {
  const headers = new Headers({
    "Cache-Control": requestId
      ? "no-store"
      : "public, max-age=60, s-maxage=300",
  });
  if (requestId) headers.set("X-Request-Id", requestId);
  return Response.json(body, {
    status,
    headers,
  });
}

function error(message: string, status: number) {
  return Response.json(
    { error: message },
    { status, headers: { "Cache-Control": "no-store" } },
  );
}

function openAlexRateLimitMessage() {
  return "OpenAlex's shared no-key daily quota is exhausted. Add a free OPENALEX_API_KEY under your Cloudflare Worker Settings → Variables and Secrets, then retry.";
}

function recoverAbstract(index: Record<string, number[]> | null | undefined) {
  if (!index) return null;
  const words: string[] = [];
  for (const [word, positions] of Object.entries(index)) {
    for (const position of positions) words[position] = word;
  }
  return words.filter(Boolean).join(" ").trim() || null;
}

function mapWork(work: OpenAlexWork) {
  return {
    id: work.id,
    sourceId: work.id,
    doi: work.doi,
    title: work.title ?? "Untitled work",
    year: work.publication_year,
    type: work.type,
    providerCitedByCount: work.cited_by_count,
    authors: (work.authorships ?? [])
      .map((item) => item.author?.display_name)
      .filter((name): name is string => Boolean(name)),
    authorEntities: (work.authorships ?? []).flatMap((item) =>
      item.author?.display_name
        ? [{ id: item.author.id ?? null, name: item.author.display_name }]
        : [],
    ),
    institutionEntities: (work.authorships ?? []).flatMap((item) =>
      (item.institutions ?? []).flatMap((institution) =>
        institution.id && institution.display_name
          ? [{ id: institution.id, name: institution.display_name }]
          : [],
      ),
    ),
    topics: (work.topics ?? [])
      .map((topic) => topic.display_name)
      .filter((name): name is string => Boolean(name)),
    topicEntities: (work.topics ?? []).flatMap((topic) =>
      topic.id && topic.display_name
        ? [{ id: topic.id, name: topic.display_name }]
        : [],
    ),
    venue: work.primary_location?.source?.display_name ?? null,
    openAccess: work.open_access?.is_oa ?? null,
    retracted: work.is_retracted ?? null,
    language: work.language ?? null,
    hasAbstract: work.has_abstract ?? null,
    hasFullText: work.has_fulltext ?? null,
    referencedWorks: work.referenced_works ?? [],
    abstract: recoverAbstract(work.abstract_inverted_index),
  };
}

function workId(value: string | null) {
  if (!value) return null;
  return (
    value.match(/(?:^|\/)(?:works\/)?(W\d+)\/?$/i)?.[1].toUpperCase() ?? null
  );
}

function openAlexUrl(path: string, env: Env, values: Record<string, string>) {
  const url = new URL(`https://api.openalex.org${path}`);
  for (const [key, value] of Object.entries(values))
    url.searchParams.set(key, value);
  if (env.OPENALEX_API_KEY)
    url.searchParams.set("api_key", env.OPENALEX_API_KEY);
  if (env.OPENALEX_MAILTO) url.searchParams.set("mailto", env.OPENALEX_MAILTO);
  return url;
}

async function fetchOpenAlex(url: URL) {
  return fetch(url, {
    headers: { Accept: "application/json" },
    signal: AbortSignal.timeout(12_000),
  });
}

const doiPattern = /^10\.\d{4,9}\/[^\s?#,|]+$/i;
const entityPatterns = {
  author: /^(?:https:\/\/openalex\.org\/)?A\d+$/i,
  venue: /^(?:https:\/\/openalex\.org\/)?S\d+$/i,
  institution: /^(?:https:\/\/openalex\.org\/)?I\d+$/i,
  topic: /^(?:https:\/\/openalex\.org\/)?T\d+$/i,
};

function dateValue(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const date = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(date.valueOf()) && date.toISOString().slice(0, 10) === value;
}

function normalizeOpenAlexId(value: string) {
  return value.replace(/^https:\/\/openalex\.org\//i, "").toUpperCase();
}

async function search(request: Request, env: Env) {
  const params = new URL(request.url).searchParams;
  const query = params.get("q")?.trim() ?? "";
  const identifier = (params.get("doi") ?? "").trim().replace(/^https?:\/\/(dx\.)?doi\.org\//i, "");
  const limit = Number(params.get("limit") ?? 24);
  const page = Number(params.get("page") ?? 1);
  const fromDate = params.get("from") ?? "";
  const toDate = params.get("to") ?? "";
  const minCitations = params.get("cited_min") ?? "";
  const maxCitations = params.get("cited_max") ?? "";
  const sort = params.get("sort") ?? "relevance";
  const direction = params.get("direction") ?? "desc";
  const retrievalMode = params.get("mode") ?? "keyword";
  const idFilters = ["author", "venue", "institution", "topic"] as const;
  const invalidId = idFilters.some((key) => {
    const value = params.get(key)?.trim() ?? "";
    return value.length > 256 || (value !== "" && !entityPatterns[key].test(value));
  });
  const language = params.get("language") ?? "";
  const publicationType = params.get("type") ?? "";
  const triStateKeys = ["open_access", "abstract", "full_text", "retracted"] as const;
  const invalidTriState = triStateKeys.some((key) => {
    const value = params.get(key);
    return value !== null && value !== "true" && value !== "false" && value !== "any";
  });
  const validCitations = (value: string) => value === "" || (/^\d{1,10}$/.test(value) && Number(value) <= 2_000_000_000);
  if (
    (query.length < 2 && !identifier) ||
    query.length > 240 ||
    identifier.length > 256 ||
    (identifier !== "" && !doiPattern.test(identifier)) ||
    invalidId ||
    (language !== "" && !/^[a-z]{2,3}$/i.test(language)) ||
    (publicationType !== "" && !/^[a-z][a-z0-9_-]{1,39}$/i.test(publicationType)) ||
    (fromDate !== "" && !dateValue(fromDate)) ||
    (toDate !== "" && !dateValue(toDate)) ||
    (fromDate !== "" && toDate !== "" && fromDate > toDate) ||
    !validCitations(minCitations) ||
    !validCitations(maxCitations) ||
    (minCitations !== "" && maxCitations !== "" && Number(minCitations) > Number(maxCitations)) ||
    invalidTriState ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 50 ||
    !Number.isInteger(page) ||
    page < 1 ||
    page > 200 ||
    !["relevance", "date", "citations", "title"].includes(sort) ||
    !["asc", "desc"].includes(direction) ||
    !["keyword", "semantic", "hybrid"].includes(retrievalMode)
  ) {
    return error(
      "Search text must be 2–240 characters unless a DOI is supplied. Filters, dates, citation ranges, sort direction, page, and result limit must use supported bounded values.",
      400,
    );
  }
  const indexedFiltersSupported = !identifier && !idFilters.some((key) => params.get(key)) && !language && !fromDate && !toDate && !minCitations && !maxCitations;
  const indexedSortSupported = page === 1 && (sort === "relevance" || sort === "title") && direction === "desc";
  const apiBase = env.EVIDENCEGRAPH_API_URL?.replace(/\/$/, "");
  let indexedFallbackReason: string | undefined;
  if (apiBase && indexedFiltersSupported && indexedSortSupported) {
    try {
      const indexed = await fetchIndexedSearch(
        apiBase,
        query,
        limit,
        {
          mode: retrievalMode as "keyword" | "semantic" | "hybrid",
          publicationType,
          openAccess: params.get("open_access") ?? "",
          hasAbstract: params.get("abstract") ?? "",
          hasFullText: params.get("full_text") ?? "",
          retracted: params.get("retracted") ?? "",
          signal: AbortSignal.timeout(12_000),
        },
      );
      return json(indexed.data, 200, indexed.requestId);
    } catch {
      indexedFallbackReason = "The indexed search service is unavailable; keyword search was used.";
    }
  } else if (retrievalMode !== "keyword") {
    indexedFallbackReason = !indexedFiltersSupported
      ? "Some selected filters are unavailable in indexed retrieval; keyword search was used."
      : "Semantic retrieval is available on the first page with descending relevance; keyword search was used.";
  }
  if (!apiBase && retrievalMode !== "keyword") indexedFallbackReason = "The indexed retrieval service is not configured; keyword search was used.";
  try {
    const filters: string[] = [];
    if (identifier) filters.push(`doi:${identifier.toLowerCase()}`);
    for (const key of idFilters) {
      const value = params.get(key)?.trim();
      if (value) {
        const field = key === "author" ? "authorships.author.id" : key === "institution" ? "authorships.institutions.id" : key === "venue" ? "primary_location.source.id" : "topics.id";
        filters.push(`${field}:${normalizeOpenAlexId(value)}`);
      }
    }
    if (language) filters.push(`language:${language.toLowerCase()}`);
    if (publicationType) filters.push(`type:${publicationType.toLowerCase()}`);
    if (fromDate) filters.push(`from_publication_date:${fromDate}`);
    if (toDate) filters.push(`to_publication_date:${toDate}`);
    if (minCitations && Number(minCitations) > 0) filters.push(`cited_by_count:>${Number(minCitations) - 1}`);
    if (maxCitations) filters.push(`cited_by_count:<${Number(maxCitations) + 1}`);
    for (const [key, field] of [["open_access", "open_access.is_oa"], ["abstract", "has_abstract"], ["full_text", "has_fulltext"], ["retracted", "is_retracted"]] as const) {
      const value = params.get(key);
      if (value === "true" || value === "false") filters.push(`${field}:${value}`);
    }
    const values: Record<string, string> = {
      per_page: String(limit),
      page: String(page),
      select: "id,doi,title,publication_year,type,cited_by_count,authorships,topics,primary_location,open_access,is_retracted,referenced_works,abstract_inverted_index,language,has_abstract,has_fulltext",
    };
    if (filters.length) values.filter = filters.join(",");
    if (!identifier && query) values.search = query;
    if (sort === "date") values.sort = `publication_date:${direction}`;
    if (sort === "citations") values.sort = `cited_by_count:${direction}`;
    const response = await fetchOpenAlex(
      openAlexUrl("/works", env, values),
    );
    if (response.status === 429)
      return error(openAlexRateLimitMessage(), 429);
    if (!response.ok)
      return error(
        `OpenAlex could not complete this search (HTTP ${response.status}). Try again shortly.`,
        502,
      );
    const payload = (await response.json()) as {
      meta?: { count?: number };
      results?: OpenAlexWork[];
    };
    return json({
      source: "OpenAlex",
      retrievedAt: new Date().toISOString(),
      datasetReleaseId: null,
      total: payload.meta?.count ?? null,
      page,
      perPage: limit,
      retrieval: {
        requestedMode: retrievalMode,
        usedMode: retrievalMode === "keyword" ? "keyword" : "keyword_fallback",
        reason: indexedFallbackReason,
        method: "OpenAlex keyword search",
      },
      rankingEvidence: [],
      works: (payload.results ?? []).map(mapWork),
    });
  } catch {
    return error(
      "OpenAlex is unavailable right now. Your search has not been saved; please retry.",
      502,
    );
  }
}

async function publication(request: Request, env: Env) {
  const rawId = new URL(request.url).searchParams.get("id")?.trim() ?? "";
  const id = workId(rawId);
  const doi = rawId.replace(/^https?:\/\/(dx\.)?doi\.org\//i, "");
  if (!rawId || rawId.length > 256 || (!id && !/^10\.\d{4,9}\/[^\s?#]+$/i.test(doi))) {
    return error("Provide an OpenAlex work ID or DOI.", 400);
  }
  const select =
    "id,doi,title,publication_year,type,cited_by_count,authorships,topics,primary_location,open_access,is_retracted,referenced_works,abstract_inverted_index,ids,publication_date";
  try {
    const response = await fetchOpenAlex(
      id
        ? openAlexUrl(`/works/${id}`, env, { select })
        : openAlexUrl("/works", env, {
            filter: `doi:${doi.toLowerCase()}`,
            per_page: "1",
            select,
          }),
    );
    if (response.status === 404) return error("No publication was found for this identifier.", 404);
    if (response.status === 429) return error(openAlexRateLimitMessage(), 429);
    if (!response.ok) return error(`OpenAlex could not load this publication (HTTP ${response.status}).`, 502);
    const payload = (await response.json()) as (OpenAlexWork & {
      ids?: Record<string, string | null>;
      publication_date?: string | null;
    }) & { results?: Array<OpenAlexWork & { ids?: Record<string, string | null>; publication_date?: string | null }> };
    const work = id ? payload : payload.results?.[0];
    if (!work) return error("No publication was found for this identifier.", 404);
    return json({
      source: "OpenAlex",
      retrievedAt: new Date().toISOString(),
      datasetReleaseId: null,
      publication: {
        ...mapWork(work),
        publicationDate: work.publication_date ?? null,
        identifiers: Object.entries(work.ids ?? {}).flatMap(([provider, value]) =>
          value ? [{ provider, value }] : [],
        ),
      },
    });
  } catch {
    return error("OpenAlex is unavailable right now. Please retry this publication.", 502);
  }
}

type EntityKind = "author" | "institution" | "topic";

function entityId(value: string, kind: EntityKind) {
  const prefix = kind === "author" ? "A" : kind === "institution" ? "I" : "T";
  const match = value.match(new RegExp(`^(?:https://openalex\\.org/)?${prefix}(\\d+)/?$`, "i"));
  return match ? `${prefix}${match[1]}` : null;
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function displayName(value: unknown) {
  const item = record(value);
  return typeof item.display_name === "string" ? item.display_name : null;
}

async function entityProfile(request: Request, env: Env) {
  const params = new URL(request.url).searchParams;
  const kind = params.get("type") as EntityKind | null;
  const rawId = params.get("id")?.trim() ?? "";
  if (!kind || !["author", "institution", "topic"].includes(kind))
    return error("Entity type must be author, institution, or topic.", 400);
  const id = entityId(rawId, kind);
  if (!id || rawId.length > 256)
    return error(`Provide a valid OpenAlex ${kind} identifier.`, 400);
  const plural = kind === "author" ? "authors" : kind === "institution" ? "institutions" : "topics";
  const workFilter = kind === "author"
    ? `authorships.author.id:${id}`
    : kind === "institution"
      ? `authorships.institutions.id:${id}`
      : `topics.id:${id}`;
  try {
    const entityResponse = await fetchOpenAlex(openAlexUrl(`/${plural}/${id}`, env, {}));
    if (entityResponse.status === 404) return error(`No resolved ${kind} was found for this identifier.`, 404);
    if (entityResponse.status === 429) return error(openAlexRateLimitMessage(), 429);
    if (!entityResponse.ok) return error(`OpenAlex could not load this ${kind} profile (HTTP ${entityResponse.status}).`, 502);
    const sourceEntity = record(await entityResponse.json());
    const select = "id,doi,title,publication_year,type,cited_by_count,authorships,topics,primary_location,open_access,is_retracted,referenced_works";
    const worksResponse = await fetchOpenAlex(openAlexUrl("/works", env, {
      filter: workFilter,
      per_page: "24",
      page: "1",
      select,
    }));
    if (worksResponse.status === 429) return error(openAlexRateLimitMessage(), 429);
    if (!worksResponse.ok) return error(`OpenAlex could not load works for this ${kind} (HTTP ${worksResponse.status}).`, 502);
    const worksPayload = await worksResponse.json() as { meta?: { count?: number }; results?: OpenAlexWork[] };
    const institutionRecords = kind === "author"
      ? sourceEntity.last_known_institutions
      : sourceEntity.associated_institutions;
    const institutions = Array.isArray(institutionRecords)
      ? institutionRecords.map(record).flatMap((item) => item.id && item.display_name ? [{ id: item.id, name: item.display_name }] : [])
      : [];
    const classNames = [sourceEntity.domain, sourceEntity.field, sourceEntity.subfield]
      .map(displayName)
      .filter((name): name is string => Boolean(name));
    return json({
      source: "OpenAlex",
      retrievedAt: new Date().toISOString(),
      datasetReleaseId: null,
      entity: {
        id: sourceEntity.id,
        name: sourceEntity.display_name,
        kind,
        orcid: sourceEntity.orcid ?? null,
        ror: sourceEntity.ror ?? null,
        countryCode: sourceEntity.country_code ?? null,
        institutionType: sourceEntity.type ?? null,
        worksCount: typeof sourceEntity.works_count === "number" ? sourceEntity.works_count : null,
        citedByCount: typeof sourceEntity.cited_by_count === "number" ? sourceEntity.cited_by_count : null,
        updatedAt: sourceEntity.updated_date ?? null,
        description: sourceEntity.description ?? null,
        classifications: classNames,
        lastKnownInstitutions: institutions,
        relatedTopics: Array.isArray(kind === "topic" ? sourceEntity.related_topics : sourceEntity.topics)
          ? (kind === "topic" ? sourceEntity.related_topics as unknown[] : sourceEntity.topics as unknown[]).map(record).flatMap((item) => item.id && item.display_name ? [{ id: item.id, name: item.display_name }] : [])
          : [],
        country: record(sourceEntity.geo).country ?? null,
        city: record(sourceEntity.geo).city ?? null,
      },
      totalWorks: worksPayload.meta?.count ?? null,
      works: (worksPayload.results ?? []).map(mapWork),
    });
  } catch {
    return error(`OpenAlex is unavailable right now. Please retry this ${kind} profile.`, 502);
  }
}

async function relationships(request: Request, env: Env) {
  const params = new URL(request.url).searchParams;
  const rawWorkId = params.get("workId")?.trim() ?? "";
  const id = workId(params.get("sourceId")) ?? workId(rawWorkId);
  const direction = params.get("direction");
  const limit = Number(params.get("limit") ?? 24);
  const offset = Number(params.get("offset") ?? 0);
  const rawCursor = params.get("cursor");
  const cursor = rawCursor?.trim() || null;
  const apiBase = env.EVIDENCEGRAPH_API_URL?.replace(/\/$/, "");
  if (
    (!rawWorkId && !params.get("sourceId")) ||
    (!id && !apiBase && !cursor) ||
    (direction !== "references" && direction !== "citations") ||
    !Number.isInteger(limit) ||
    limit < 1 ||
    limit > 50 ||
    (params.has("cursor") && (!cursor || cursor.length > 256 || /[\u0000-\u001f\u007f]/.test(cursor))) ||
    (cursor !== null && params.has("offset")) ||
    !Number.isInteger(offset) ||
    offset < 0 ||
    (!cursor && offset > 200)
  ) {
    return error(
      "Provide a work, direction (references or citations), limit (1–50), and either a valid cursor or offset (0–200).",
      400,
    );
  }

  if (apiBase) {
    try {
      const indexedId = rawWorkId || id || "";
      const indexed = await fetchIndexedRelationships(
        apiBase,
        indexedId,
        direction,
        limit,
        { ...(cursor ? { cursor } : { offset }), signal: AbortSignal.timeout(12_000) },
      );
      return json(indexed.data, 200, indexed.requestId);
    } catch {
      if (cursor) {
        return error(
          "The indexed citation neighborhood could not continue from this cursor. Retry when the indexed source is available.",
          503,
        );
      }
      // The indexed API is optional; continue with the live OpenAlex path.
    }
  }

  if (cursor) {
    return error(
      "Indexed cursor pagination is unavailable because the indexed source is not configured.",
      503,
    );
  }

  if (!id)
    return error(
      "The indexed API is unavailable and this work has no OpenAlex identifier to use for live expansion.",
      422,
    );

  let failedStatus = 0;
  try {
    let total = 0;
    let works: OpenAlexWork[] = [];
    const select =
      "id,doi,title,publication_year,type,cited_by_count,authorships,topics,primary_location,open_access,is_retracted,referenced_works,abstract_inverted_index";
    if (direction === "references") {
      const sourceResponse = await fetchOpenAlex(
        openAlexUrl(`/works/${id}`, env, { select: "id,referenced_works" }),
      );
      if (!sourceResponse.ok) {
        failedStatus = sourceResponse.status;
        throw new Error("OpenAlex work lookup failed");
      }
      const source = (await sourceResponse.json()) as {
        referenced_works?: string[];
      };
      const ids = (source.referenced_works ?? [])
        .slice(offset, offset + limit)
        .map((value) => workId(value))
        .filter((value): value is string => Boolean(value));
      total = (source.referenced_works ?? []).length;
      if (ids.length) {
        const response = await fetchOpenAlex(
          openAlexUrl("/works", env, {
            filter: `openalex_id:${ids.join("|")}`,
            per_page: String(ids.length),
            select,
          }),
        );
        if (!response.ok) {
          failedStatus = response.status;
          throw new Error("OpenAlex references lookup failed");
        }
        const payload = (await response.json()) as { results?: OpenAlexWork[] };
        const byId = new Map(
          (payload.results ?? []).map((work) => [work.id, work]),
        );
        works = ids
          .map((value) => byId.get(`https://openalex.org/${value}`))
          .filter((work): work is OpenAlexWork => Boolean(work));
      }
    } else {
      const response = await fetchOpenAlex(
        openAlexUrl("/works", env, {
          filter: `cites:${id}`,
          page: String(Math.floor(offset / 24) + 1),
          per_page: String(limit),
          select,
        }),
      );
      if (!response.ok) {
        failedStatus = response.status;
        throw new Error("OpenAlex citations lookup failed");
      }
      const payload = (await response.json()) as {
        meta?: { count?: number };
        results?: OpenAlexWork[];
      };
      total = payload.meta?.count ?? 0;
      works = payload.results ?? [];
    }
    return json({
      source: "OpenAlex",
      retrievedAt: new Date().toISOString(),
      datasetReleaseId: null,
      total,
      works: works.map(mapWork),
    });
  } catch {
    if (failedStatus === 429)
      return error(openAlexRateLimitMessage(), 429);
    return error(
      "OpenAlex could not load this citation neighborhood. Please retry.",
      502,
    );
  }
}

async function observatory(request: Request, env: Env) {
  const params = new URL(request.url).searchParams;
  const releaseId = params.get("releaseId")?.trim() || null;
  if (releaseId && (releaseId.length > 256 || /[\u0000-\u001f\u007f]/.test(releaseId))) {
    return error("Release identifier must be at most 256 characters and contain no control characters.", 400);
  }
  const apiBase = env.EVIDENCEGRAPH_API_URL?.replace(/\/$/, "");
  if (!apiBase) return json({ generatedAt: new Date().toISOString(), available: false,
    reason: "The indexed dataset service is not configured.", releases: [] });
  try {
    const result = await fetchIndexedObservatory(apiBase, releaseId, AbortSignal.timeout(12_000));
    return json(result.data, 200, result.requestId);
  } catch {
    return error("Release observatory data is unavailable from the indexed source. Retry later.", 503);
  }
}

async function atlas(request: Request, env: Env) {
  const params = new URL(request.url).searchParams;
  const projectionId = params.get("projection_id") ?? "";
  const query = params.get("q")?.trim() ?? "";
  const topic = params.get("topic")?.trim() ?? "";
  const fromYear = params.get("from_year") ?? "";
  const toYear = params.get("to_year") ?? "";
  const publicationType = params.get("publication_type") ?? "";
  const openAccess = params.get("open_access") ?? "";
  const limit = Number(params.get("limit") ?? 2000);
  const year = (value: string) => value === "" || (/^\d{4}$/.test(value) && Number(value) >= 1000 && Number(value) <= 3000);
  if (
    (projectionId && !/^[a-f0-9]{64}$/i.test(projectionId)) ||
    (query && (query.length < 2 || query.length > 240)) ||
    (topic.length > 160 || /[\u0000-\u001f\u007f]/.test(topic)) ||
    !year(fromYear) || !year(toYear) ||
    (fromYear && toYear && fromYear > toYear) ||
    (publicationType && !/^[a-z][a-z0-9_-]{0,39}$/i.test(publicationType)) ||
    !["", "true", "false"].includes(openAccess) ||
    !Number.isInteger(limit) || limit < 1 || limit > 5000
  ) {
    return error("Atlas filters and limits must use supported bounded values.", 400);
  }
  const apiBase = env.EVIDENCEGRAPH_API_URL?.replace(/\/$/, "");
  if (!apiBase) return json({ available: false, reason: "The indexed dataset service is not configured.", projections: [] });
  try {
    const result = await fetchIndexedAtlas(apiBase, params, AbortSignal.timeout(12_000));
    return json(result.data, 200, result.requestId);
  } catch {
    return error("Semantic atlas data is unavailable from the indexed source. Retry later.", 503);
  }
}

async function citationEvidence(request: Request, env: Env) {
  const params = new URL(request.url).searchParams;
  const workId = params.get("workId")?.trim() ?? "";
  const direction = params.get("direction");
  const limit = Number(params.get("limit") ?? 24);
  const offset = Number(params.get("offset") ?? 0);
  if (!workId || workId.length > 256 || /[\u0000-\u001f\u007f]/.test(workId) ||
      (direction !== "references" && direction !== "citations") ||
      !Number.isInteger(limit) || limit < 1 || limit > 50 ||
      !Number.isInteger(offset) || offset < 0 || offset > 10_000) {
    return error("Provide a work identifier, direction (references or citations), limit (1–50), and offset (0–10000).", 400);
  }
  const apiBase = env.EVIDENCEGRAPH_API_URL?.replace(/\/$/, "");
  if (!apiBase) return json({ source: "unavailable", retrievedAt: new Date().toISOString(),
    datasetReleaseId: null, workId, direction, total: null, edges: [], unresolvedTotal: null,
    unresolvedReferences: [], sourceCoverage: [] });
  try {
    const result = await fetchIndexedCitationEvidence(
      apiBase, workId, direction, limit, offset, AbortSignal.timeout(12_000),
    );
    return json(result.data, 200, result.requestId);
  } catch {
    return error("Citation evidence is unavailable from the indexed source. Retry later.", 503);
  }
}

async function citationContexts(request: Request, env: Env) {
  const params = new URL(request.url).searchParams;
  const workId = params.get("workId")?.trim() ?? "";
  const direction = params.get("direction");
  const limit = Number(params.get("limit") ?? 24);
  const offset = Number(params.get("offset") ?? 0);
  if (
    !workId || workId.length > 256 || /[\u0000-\u001f\u007f]/.test(workId) ||
    (direction !== "references" && direction !== "citations") ||
    !Number.isInteger(limit) || limit < 1 || limit > 50 ||
    !Number.isInteger(offset) || offset < 0 || offset > 10_000
  ) {
    return error("Provide a work identifier, direction (references or citations), limit (1–50), and offset (0–10000).", 400);
  }
  const apiBase = env.EVIDENCEGRAPH_API_URL?.replace(/\/$/, "");
  if (!apiBase) {
    return json({ source: "unavailable", retrievedAt: new Date().toISOString(),
      datasetReleaseId: null, total: 0, contexts: [] });
  }
  try {
    const result = await fetchIndexedCitationContexts(
      apiBase, workId, direction, limit, offset, AbortSignal.timeout(12_000),
    );
    return json(result.data, 200, result.requestId);
  } catch {
    return error("Citation contexts are unavailable from the indexed source. Retry later.", 503);
  }
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/api/search") {
      if (request.method !== "GET") return error("Method not allowed.", 405);
      return search(request, env);
    }
    if (url.pathname === "/api/work") {
      if (request.method !== "GET") return error("Method not allowed.", 405);
      return publication(request, env);
    }
    if (url.pathname === "/api/entity") {
      if (request.method !== "GET") return error("Method not allowed.", 405);
      return entityProfile(request, env);
    }
    if (url.pathname === "/api/relationships") {
      if (request.method !== "GET") return error("Method not allowed.", 405);
      return relationships(request, env);
    }
    if (url.pathname === "/api/observatory") {
      if (request.method !== "GET") return error("Method not allowed.", 405);
      return observatory(request, env);
    }
    if (url.pathname === "/api/atlas") {
      if (request.method !== "GET") return error("Method not allowed.", 405);
      return atlas(request, env);
    }
    if (url.pathname === "/api/citation-evidence") {
      if (request.method !== "GET") return error("Method not allowed.", 405);
      return citationEvidence(request, env);
    }
    if (url.pathname === "/api/citation-contexts") {
      if (request.method !== "GET") return error("Method not allowed.", 405);
      return citationContexts(request, env);
    }
    if (url.pathname.startsWith("/api/")) return error("Not found.", 404);
    if (request.method === "GET" && /^\/paper\/[^/]+\/?$/.test(url.pathname)) {
      return env.ASSETS.fetch(new Request(new URL("/", url), request));
    }
    if (request.method === "GET" && /^\/(author|institution|topic)\/[^/]+\/?$/.test(url.pathname)) {
      return env.ASSETS.fetch(new Request(new URL("/", url), request));
    }
    if (request.method === "GET" && /^\/atlas\/?$/.test(url.pathname)) {
      return env.ASSETS.fetch(new Request(new URL("/atlas.html", url), request));
    }
    return env.ASSETS.fetch(request);
  },
};
