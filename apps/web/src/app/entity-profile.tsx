/* eslint @next/next/no-html-link-for-pages: "off" -- entity routes use Worker fallbacks in the static export. */
"use client";

import { useEffect, useMemo, useState } from "react";

type EntityKind = "author" | "institution" | "topic";
type RelatedEntity = { id: string; name: string };
type ProfileWork = {
  id: string;
  title: string;
  year: number | null;
  doi: string | null;
  referencedWorks: string[];
  authorEntities?: Array<{ id: string | null; name: string }>;
  institutionEntities?: RelatedEntity[];
  topicEntities?: RelatedEntity[];
};
type Entity = {
  id: string;
  name: string;
  kind: EntityKind;
  orcid: string | null;
  ror: string | null;
  countryCode: string | null;
  institutionType: string | null;
  worksCount: number | null;
  citedByCount: number | null;
  updatedAt: string | null;
  description: string | null;
  classifications: string[];
  lastKnownInstitutions: RelatedEntity[];
  relatedTopics: RelatedEntity[];
  country: string | null;
  city: string | null;
};
type EntityResponse = {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  entity: Entity;
  totalWorks: number | null;
  works: ProfileWork[];
};

const labels: Record<EntityKind, string> = {
  author: "Author",
  institution: "Institution",
  topic: "Topic",
};

function routeFor(kind: EntityKind, id: string) {
  return `/${kind}/${encodeURIComponent(id)}`;
}

function uniqueById<T extends RelatedEntity>(items: T[]) {
  const unique = new Map<string, T>();
  for (const item of items) if (!unique.has(item.id)) unique.set(item.id, item);
  return [...unique.values()].sort((a, b) => a.name.localeCompare(b.name));
}

export function EntityProfile({ kind, identifier }: { kind: EntityKind; identifier: string }) {
  const [data, setData] = useState<EntityResponse | null>(null);
  const [tab, setTab] = useState("Overview");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams({ type: kind, id: identifier });
    fetch(`/api/entity?${params}`, { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok) throw new Error(body.error ?? `The ${kind} profile could not be loaded.`);
        return body as EntityResponse;
      })
      .then((result) => {
        setData(result);
        setError(null);
      })
      .catch((reason: unknown) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : `The ${kind} profile could not be loaded.`);
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [identifier, kind]);

  const collaborators = useMemo(() => {
    if (!data) return [];
    const counts = new Map<string, { id: string; name: string; works: number }>();
    for (const work of data.works) {
      for (const author of work.authorEntities ?? []) {
        if (!author.id || author.id === data.entity.id) continue;
        const current = counts.get(author.id) ?? { id: author.id, name: author.name, works: 0 };
        current.works += 1;
        counts.set(author.id, current);
      }
    }
    return [...counts.values()].sort((a, b) => b.works - a.works || a.name.localeCompare(b.name));
  }, [data]);

  const affiliations = useMemo(() => uniqueById([
    ...(data?.entity.lastKnownInstitutions ?? []),
    ...(data?.works.flatMap((work) => work.institutionEntities ?? []) ?? []),
  ]), [data]);

  const topics = useMemo(() => uniqueById([
    ...(data?.entity.relatedTopics ?? []),
    ...(data?.works.flatMap((work) => work.topicEntities ?? []) ?? []),
  ]), [data]);

  const citationLinks = useMemo(() => {
    if (!data) return [];
    const ids = new Set(data.works.map((work) => work.id));
    return data.works.flatMap((work) => work.referencedWorks
      .filter((target) => ids.has(target) && target !== work.id)
      .map((target) => ({ from: work, to: data.works.find((candidate) => candidate.id === target)! })));
  }, [data]);

  const sectionTabs = ["Overview", "Works", kind === "author" ? "Co-authors" : "Authors", "Affiliations & topics", "Citation links"];
  const unresolvedAuthorCount = data?.works.reduce(
    (count, work) => count + (work.authorEntities ?? []).filter((author) => !author.id).length,
    0,
  ) ?? 0;
  const entityLinks = (items: RelatedEntity[], target: EntityKind, empty: string) => items.length
    ? <ul className="entity-link-list">{items.map((item) => <li key={item.id}><a href={routeFor(target, item.id)}>{item.name}</a><span>{item.id}</span></li>)}</ul>
    : <p className="entity-empty">{empty}</p>;

  return <main className="paper-profile entity-profile">
    <a className="profile-back" href="/">← Back to citation explorer</a>
    {loading ? <p role="status">Loading {labels[kind].toLowerCase()} profile…</p> : null}
    {error ? <section className="profile-error" role="alert"><h1>{labels[kind]} profile unavailable</h1><p>{error}</p><p>Check the stable provider identifier. Names alone are not used to resolve this profile.</p></section> : null}
    {data ? <>
      <header className="profile-header">
        <p className="profile-eyebrow">{labels[kind].toUpperCase()} PROFILE · {data.entity.id}</p>
        <h1>{data.entity.name || `${labels[kind]} name unavailable`}</h1>
        <p className="profile-provenance">Retrieved {new Date(data.retrievedAt).toLocaleString()} from {data.source}. {data.datasetReleaseId ? `Release ${data.datasetReleaseId}.` : "Live provider record; no dataset release is attached."}</p>
      </header>
      <nav className="profile-tabs" aria-label={`${labels[kind]} profile sections`}>
        {sectionTabs.map((item) => <button type="button" key={item} onClick={() => setTab(item)} aria-current={tab === item ? "page" : undefined}>{item}</button>)}
      </nav>
      <section className="profile-content" aria-live="polite">
        {tab === "Overview" ? <>
          <div className="profile-grid">
            <article><h2>Provider identifiers</h2><dl><div><dt>OpenAlex ID</dt><dd>{data.entity.id}</dd></div>
              {kind === "author" ? <div><dt>ORCID</dt><dd>{data.entity.orcid ?? "Unavailable from source"}</dd></div> : null}
              {kind === "institution" ? <><div><dt>ROR</dt><dd>{data.entity.ror ?? "Unavailable from source"}</dd></div><div><dt>Country</dt><dd>{[data.entity.country, data.entity.countryCode].filter(Boolean).join(" · ") || "Unavailable from source"}</dd></div><div><dt>Institution type</dt><dd>{data.entity.institutionType ?? "Unavailable from source"}</dd></div></> : null}
              {kind === "topic" ? <div><dt>Classification</dt><dd>{data.entity.classifications.length ? data.entity.classifications.join(" / ") : "Unavailable from source"}</dd></div> : null}
              <div><dt>Source updated</dt><dd>{data.entity.updatedAt ?? "Unavailable from source"}</dd></div>
            </dl></article>
            <article><h2>Provider metrics</h2><dl><div><dt>Provider-reported works</dt><dd>{data.entity.worksCount ?? "Unavailable"}</dd></div><div><dt>Works matching profile query</dt><dd>{data.totalWorks ?? "Unavailable"}</dd></div><div><dt>Provider-reported citations</dt><dd>{data.entity.citedByCount ?? "Unavailable"}</dd></div></dl></article>
          </div>
          {kind === "topic" ? <article><h2>Provider description</h2><p>{data.entity.description ?? "No topic description was supplied by the source."}</p></article> : null}
          {kind === "author" ? <article><h2>Identity resolution</h2><p>This page is keyed to the stable provider ID above. Co-authors are combined only when the source supplies matching author IDs; identical names without a shared ID remain separate and unresolved name-only entries are not merged.</p></article> : null}
          <article><h2>Source coverage and provenance</h2><p>{data.source} supplied the entity record and the matching works list. The works query total is {data.totalWorks ?? "unknown"}; this profile displays up to {data.works.length} works from its first result page. These are provider results, not complete corpus-wide coverage.</p><p>Fields available on this record: display name {data.entity.name ? "observed" : "unavailable"}; OpenAlex ID observed; external identifier {kind === "author" ? data.entity.orcid ? "observed" : "unavailable" : kind === "institution" ? data.entity.ror ? "observed" : "unavailable" : data.entity.classifications.length ? "observed" : "unavailable"}; works count {data.entity.worksCount === null ? "unavailable" : "observed"}; citation count {data.entity.citedByCount === null ? "unavailable" : "observed"}.</p></article>
        </> : null}
        {tab === "Works" ? <><h2>Works for this {labels[kind].toLowerCase()}</h2><p className="profile-scope">Showing {data.works.length} of {data.totalWorks ?? "an unknown number of"} matching works from {data.source}{data.datasetReleaseId ? `, release ${data.datasetReleaseId}` : " live lookup"}.</p>{data.works.length ? <ul className="profile-work-list">{data.works.map((work) => <li key={work.id}><a href={`/paper/${encodeURIComponent(work.id)}`}>{work.title}</a><span>{work.year ?? "Year unknown"}{work.doi ? ` · ${work.doi}` : ""}</span></li>)}</ul> : <p className="entity-empty">No works were returned for this resolved identifier in the current provider scope.</p>}</> : null}
        {tab === (kind === "author" ? "Co-authors" : "Authors") ? <><h2>{kind === "author" ? "Co-authors" : "Authors represented in returned works"}</h2><p className="profile-scope">Counts below are the number of returned works in which each stable author ID appears. Names are display labels only.</p>{kind === "author" ? collaborators.length ? <ul className="entity-link-list">{collaborators.map((person) => <li key={person.id}><a href={routeFor("author", person.id)}>{person.name}</a><span>{person.works} returned works · {person.id}</span></li>)}</ul> : <p className="entity-empty">No resolved co-author IDs were supplied in the returned works.</p> : entityLinks(uniqueById(data.works.flatMap((work) => work.authorEntities ?? []).filter((author): author is { id: string; name: string } => Boolean(author.id)).map((author) => ({ id: author.id, name: author.name }))), "author", "No resolved author IDs were supplied in the returned works.")}{unresolvedAuthorCount ? <p className="entity-empty">{unresolvedAuthorCount} author entries in the returned works have no stable ID. They remain unresolved and are excluded from ID-based profile links.</p> : null}</> : null}
        {tab === "Affiliations & topics" ? <><h2>Affiliations</h2>{kind === "institution" ? <p>{[data.entity.city, data.entity.country, data.entity.countryCode].filter(Boolean).join(" · ") || "Location unavailable from source"}</p> : entityLinks(affiliations, "institution", "No affiliation IDs were supplied in this profile or its returned works.")}<h2>Topics and classifications</h2>{kind === "topic" ? <p>{data.entity.classifications.length ? data.entity.classifications.join(" / ") : "No topic hierarchy was supplied by the source."}</p> : entityLinks(topics, "topic", "No topic IDs were supplied in the returned works.")}</> : null}
        {tab === "Citation links" ? <><h2>Observed citation links within returned works</h2><p className="profile-scope">{citationLinks.length} directed reference edges were observed between works in this page’s returned set. Only edges whose source and target are both in the set are listed; this bounded view does not describe citation links outside the displayed scope.</p>{citationLinks.length ? <ul className="entity-citation-list">{citationLinks.map(({ from, to }) => <li key={`${from.id}:${to.id}`}><a href={`/paper/${encodeURIComponent(from.id)}`}>{from.title}</a><span>cites</span><a href={`/paper/${encodeURIComponent(to.id)}`}>{to.title}</a></li>)}</ul> : <p className="entity-empty">No internal citation links were observed among the returned works. This does not indicate that these works have no citations.</p>}</> : null}
      </section>
    </> : null}
  </main>;
}
