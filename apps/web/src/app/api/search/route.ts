import { NextRequest, NextResponse } from "next/server";
import { z } from "zod";

const querySchema = z.object({
  q: z.string().trim().min(2).max(240),
  limit: z.coerce.number().int().min(1).max(50).default(20),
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
  const text = words.filter(Boolean).join(" ").trim();
  return text || null;
}

export async function GET(request: NextRequest) {
  const parsed = querySchema.safeParse({
    q: request.nextUrl.searchParams.get("q"),
    limit: request.nextUrl.searchParams.get("limit") ?? undefined,
  });

  if (!parsed.success) {
    return NextResponse.json(
      {
        error:
          "Enter a search of 2–240 characters and use a result limit from 1 to 50.",
      },
      { status: 400 },
    );
  }

  const apiBase = process.env.EVIDENCEGRAPH_API_URL?.replace(/\/$/, "");
  if (apiBase) {
    try {
      const response = await fetch(
        `${apiBase}/api/v1/search?q=${encodeURIComponent(parsed.data.q)}&limit=${parsed.data.limit}`,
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

  const url = new URL("https://api.openalex.org/works");
  url.searchParams.set("search", parsed.data.q);
  url.searchParams.set("per_page", String(parsed.data.limit));
  url.searchParams.set(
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
    url.searchParams.set("api_key", process.env.OPENALEX_API_KEY);
  }
  if (process.env.OPENALEX_MAILTO) {
    url.searchParams.set("mailto", process.env.OPENALEX_MAILTO);
  }

  try {
    const response = await fetch(url, {
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal: AbortSignal.timeout(12_000),
    });
    if (!response.ok) {
      return NextResponse.json(
        {
          error: `OpenAlex could not complete this search (HTTP ${response.status}). Try again shortly.`,
        },
        { status: 502 },
      );
    }

    const payload = (await response.json()) as {
      meta?: { count?: number };
      results?: OpenAlexWork[];
    };
    const works = (payload.results ?? []).map((work) => ({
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
    }));

    return NextResponse.json(
      {
        source: "OpenAlex",
        retrievedAt: new Date().toISOString(),
        datasetReleaseId: null,
        total: payload.meta?.count ?? null,
        works,
      },
      { headers: { "Cache-Control": "no-store" } },
    );
  } catch {
    return NextResponse.json(
      {
        error:
          "OpenAlex is unavailable right now. Your search has not been saved; please retry.",
      },
      { status: 502 },
    );
  }
}
