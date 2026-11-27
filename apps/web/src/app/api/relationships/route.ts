import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";

const paramsSchema = z.object({
  workId: z.string().trim().min(1).max(240),
  sourceId: z.string().trim().max(240).optional(),
  direction: z.enum(["references", "citations"]),
  limit: z.coerce.number().int().min(1).max(50).default(24),
  offset: z.coerce.number().int().min(0).max(200).default(0),
});

type OpenAlexWork = {
  id: string;
  doi: string | null;
  title: string | null;
  publication_year: number | null;
  type: string | null;
  cited_by_count: number | null;
  authorships?: Array<{
    author?: { id?: string | null; display_name?: string | null };
  }>;
  topics?: Array<{ id?: string | null; display_name?: string | null }>;
  primary_location?: {
    source?: { display_name?: string | null } | null;
  } | null;
  open_access?: { is_oa?: boolean | null } | null;
  is_retracted?: boolean | null;
  referenced_works?: string[];
  abstract_inverted_index?: Record<string, number[]> | null;
};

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
      .map((authorship) => authorship.author?.display_name)
      .filter((name): name is string => Boolean(name)),
    authorEntities: (work.authorships ?? []).flatMap((authorship) => {
      const author = authorship.author;
      return author?.display_name
        ? [{ id: author.id ?? null, name: author.display_name }]
        : [];
    }),
    topics: (work.topics ?? [])
      .map((topic) => topic.display_name)
      .filter((name): name is string => Boolean(name)),
    venue: work.primary_location?.source?.display_name ?? null,
    openAccess: work.open_access?.is_oa ?? null,
    retracted: work.is_retracted ?? null,
    referencedWorks: work.referenced_works ?? [],
    abstract: recoverAbstract(work.abstract_inverted_index),
  };
}

function openAlexWorkId(value: string | undefined) {
  if (!value) return null;
  const match = value.match(/(?:^|\/)(?:works\/)?(W\d+)\/?$/i);
  return match?.[1]?.toUpperCase() ?? null;
}

export async function GET(request: NextRequest) {
  const parsed = paramsSchema.safeParse({
    workId: request.nextUrl.searchParams.get("workId"),
    sourceId: request.nextUrl.searchParams.get("sourceId") ?? undefined,
    direction: request.nextUrl.searchParams.get("direction"),
    limit: request.nextUrl.searchParams.get("limit") ?? undefined,
    offset: request.nextUrl.searchParams.get("offset") ?? undefined,
  });
  if (!parsed.success) {
    return NextResponse.json(
      {
        error:
          "Provide a work, direction (references or citations), limit (1–50), and offset (0–200).",
      },
      { status: 400 },
    );
  }

  const { workId, sourceId, direction, limit, offset } = parsed.data;
  const apiBase = process.env.EVIDENCEGRAPH_API_URL?.replace(/\/$/, "");
  if (apiBase) {
    try {
      const response = await fetch(
        `${apiBase}/api/v1/works/${encodeURIComponent(workId)}/relationships?direction=${direction}&limit=${limit}&offset=${offset}`,
        { cache: "no-store", signal: AbortSignal.timeout(12_000) },
      );
      const body = await response.json();
      return NextResponse.json(body, {
        status: response.status,
        headers: { "Cache-Control": "no-store" },
      });
    } catch {
      return NextResponse.json(
        {
          error:
            "The EvidenceGraph API is unavailable right now. Please retry.",
        },
        { status: 502 },
      );
    }
  }

  const openAlexId = openAlexWorkId(sourceId) ?? openAlexWorkId(workId);
  if (!openAlexId) {
    return NextResponse.json(
      { error: "This work has no supported OpenAlex identifier to expand." },
      { status: 422 },
    );
  }

  const headers = { Accept: "application/json" };
  const params = new URLSearchParams();
  params.set("per_page", String(limit));
  params.set(
    "select",
    [
      "id",
      "doi",
      "title",
      "publication_year",
      "type",
      "cited_by_count",
      "authorships",
      "topics",
      "primary_location",
      "open_access",
      "is_retracted",
      "referenced_works",
      "abstract_inverted_index",
    ].join(","),
  );
  if (process.env.OPENALEX_API_KEY) {
    params.set("api_key", process.env.OPENALEX_API_KEY);
  }
  if (process.env.OPENALEX_MAILTO) {
    params.set("mailto", process.env.OPENALEX_MAILTO);
  }

  let total = 0;
  let results: OpenAlexWork[] = [];
  try {
    if (direction === "references") {
      const sourceParams = new URLSearchParams({
        select: "id,referenced_works",
      });
      if (process.env.OPENALEX_API_KEY) {
        sourceParams.set("api_key", process.env.OPENALEX_API_KEY);
      }
      if (process.env.OPENALEX_MAILTO) {
        sourceParams.set("mailto", process.env.OPENALEX_MAILTO);
      }
      const sourceResponse = await fetch(
        `https://api.openalex.org/works/${openAlexId}?${sourceParams}`,
        { cache: "no-store", headers, signal: AbortSignal.timeout(12_000) },
      );
      if (!sourceResponse.ok) throw new Error("OpenAlex work lookup failed.");
      const sourceWork = (await sourceResponse.json()) as {
        referenced_works?: string[];
      };
      const referenceIds = sourceWork.referenced_works ?? [];
      total = referenceIds.length;
      const pageIds = referenceIds
        .slice(offset, offset + limit)
        .map(openAlexWorkId);
      const validIds = pageIds.filter((id): id is string => id !== null);
      if (validIds.length) {
        params.set("filter", `openalex_id:${validIds.join("|")}`);
        params.set("per_page", String(validIds.length));
        const referencesResponse = await fetch(
          `https://api.openalex.org/works?${params}`,
          { cache: "no-store", headers, signal: AbortSignal.timeout(12_000) },
        );
        if (!referencesResponse.ok)
          throw new Error("OpenAlex references lookup failed.");
        const payload = (await referencesResponse.json()) as {
          results?: OpenAlexWork[];
        };
        results = payload.results ?? [];
        const byId = new Map(results.map((work) => [work.id, work]));
        results = validIds
          .map((id) => byId.get(`https://openalex.org/${id}`))
          .filter((work): work is OpenAlexWork => Boolean(work));
      }
    } else {
      params.set("filter", `cites:${openAlexId}`);
      params.set("page", String(Math.floor(offset / 24) + 1));
      const citationsResponse = await fetch(
        `https://api.openalex.org/works?${params}`,
        { cache: "no-store", headers, signal: AbortSignal.timeout(12_000) },
      );
      if (!citationsResponse.ok)
        throw new Error("OpenAlex citations lookup failed.");
      const payload = (await citationsResponse.json()) as {
        meta?: { count?: number };
        results?: OpenAlexWork[];
      };
      total = payload.meta?.count ?? 0;
      results = payload.results ?? [];
    }
  } catch {
    return NextResponse.json(
      {
        error:
          "OpenAlex could not load this citation neighborhood. Please retry.",
      },
      { status: 502 },
    );
  }

  return NextResponse.json(
    {
      source: "OpenAlex",
      retrievedAt: new Date().toISOString(),
      datasetReleaseId: null,
      total,
      works: results.map(mapWork),
    },
    { headers: { "Cache-Control": "no-store" } },
  );
}
