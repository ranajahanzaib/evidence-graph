/* eslint @next/next/no-html-link-for-pages: "off" -- profiles are served by Worker fallback routes in the static export. */
"use client";

import { useEffect, useMemo, useState, useSyncExternalStore } from "react";

type ProfileWork = {
  id: string;
  sourceId: string | null;
  doi: string | null;
  title: string;
  year: number | null;
  publicationDate: string | null;
  type: string | null;
  providerCitedByCount: number | null;
  authors: string[];
  topics: string[];
  venue: string | null;
  openAccess: boolean | null;
  retracted: boolean | null;
  referencedWorks: string[];
  abstract: string | null;
  identifiers: Array<{ provider: string; value: string }>;
};

type Work = Pick<ProfileWork, "id" | "title" | "year" | "doi">;
type RelationshipResponse = {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  total: number | null;
  works: Work[];
};
type CitationEvidenceResponse = {
  source: string;
  retrievedAt: string;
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
    release_id: string; source: string; source_release: string | null; retrieved_at: string;
    citation_edges: number; unresolved_references: number; report: Record<string, number | null>;
  }>;
};
type ProfileResponse = {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  publication: ProfileWork;
};

const tabs = ["Overview", "References", "Citing works", "Citation evidence", "Timeline", "Metrics"] as const;
type Tab = (typeof tabs)[number];

function subscribeToTabUrl(onChange: () => void) {
  window.addEventListener("popstate", onChange);
  return () => window.removeEventListener("popstate", onChange);
}

function requestedTabFromUrl(): Tab | null {
  const value = new URLSearchParams(window.location.search).get("tab");
  return value && tabs.includes(value as Tab) ? (value as Tab) : null;
}

function publicationDate(value: string | null) {
  if (!value) return "Date unavailable";
  const timestamp = Date.parse(`${value}T00:00:00Z`);
  return Number.isNaN(timestamp)
    ? "Date unavailable"
    : new Intl.DateTimeFormat(undefined, { dateStyle: "long", timeZone: "UTC" }).format(timestamp);
}

function EvidenceDirection({ title, data }: { title: string; data: CitationEvidenceResponse }) {
  const edges = data.edges.length ? <ol className="citation-evidence-list">{data.edges.map((edge) => <li key={`${edge.citing_work_id}:${edge.cited_work_id}`}>
    <strong>{edge.citing_work_id} → {edge.cited_work_id}</strong>
    {edge.evidence.length ? <ul>{edge.evidence.map((item) => <li key={`${item.provider}:${item.source_release}`}>
      {item.provider} · release {item.source_release}{item.source_record_id ? ` · record ${item.source_record_id}` : ""}{item.influential === null ? "" : item.influential ? " · provider marked influential" : " · provider did not mark influential"}
    </li>)}</ul> : <p>No source provenance entry is stored for this canonical edge.</p>}
  </li>)}</ol> : <p className="profile-empty">No canonical citation edges are recorded in this indexed direction. This is not evidence of a provider-reported zero.</p>;
  return <section className="citation-evidence-direction">
    <h3>{title}</h3>
    <p className="profile-scope">{data.total === null ? "Indexed edge total unavailable" : `${data.total.toLocaleString()} canonical edges in the indexed corpus`}. Response retrieved {new Date(data.retrievedAt).toLocaleString()}.</p>
    {edges}
    {title === "References" ? <>
      <h4>Unresolved reference identifiers</h4>
      <p className="profile-scope">{data.unresolvedTotal === null ? "Unresolved-reference total unavailable." : `${data.unresolvedTotal.toLocaleString()} unresolved identifiers recorded for this work.`}</p>
      {data.unresolvedReferences.length ? <ul>{data.unresolvedReferences.map((item) => <li key={`${item.provider}:${item.source_release}:${item.external_identifier}`}>
        <strong>{item.external_identifier}</strong> · {item.provider} · release {item.source_release} · {item.reason}
      </li>)}</ul> : <p className="profile-empty">No unresolved identifiers are recorded on this page.</p>}
    </> : null}
    <details className="citation-source-coverage"><summary>Published source-release coverage</summary>
      <p>These counts are corpus-wide records by release. A zero means zero rows are stored; it does not establish provider completeness for this work.</p>
      {data.sourceCoverage.map((release) => <article key={release.release_id}>
        <h4>{release.source} · {release.source_release ?? release.release_id}</h4>
        <p>Retrieved {new Date(release.retrieved_at).toLocaleString()} · {release.citation_edges.toLocaleString()} provider edge records · {release.unresolved_references.toLocaleString()} unresolved identifiers</p>
        <ul>{Object.entries(release.report).map(([name, value]) => <li key={name}>{name}: {value === null ? "Not recorded by this release" : value.toLocaleString()}</li>)}</ul>
      </article>)}
    </details>
  </section>;
}

export function PaperProfile({ identifier }: { identifier: string }) {
  const [profile, setProfile] = useState<ProfileResponse | null>(null);
  const [references, setReferences] = useState<RelationshipResponse | null>(null);
  const [citations, setCitations] = useState<RelationshipResponse | null>(null);
  const [citationEvidence, setCitationEvidence] = useState<{ references: CitationEvidenceResponse; citations: CitationEvidenceResponse } | null>(null);
  const [citationEvidenceError, setCitationEvidenceError] = useState<string | null>(null);
  const requestedTab = useSyncExternalStore(subscribeToTabUrl, requestedTabFromUrl, () => null);
  const [tabOverride, setTabOverride] = useState<Tab | null>(null);
  const tab = tabOverride ?? requestedTab ?? "Overview";
  const [loading, setLoading] = useState(true);
  const [relationshipError, setRelationshipError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const load = async () => {
      try {
        const result = await fetch(`/api/work?id=${encodeURIComponent(identifier)}`, { signal: controller.signal, cache: "no-store" });
        const body = await result.json();
        if (!result.ok) throw new Error(body.error ?? "Publication could not be loaded.");
        const data = body as ProfileResponse;
        setProfile(data);
        setError(null);
        const params = new URLSearchParams({ workId: data.publication.id, sourceId: data.publication.id, limit: "24", offset: "0" });
        try {
          const values = await Promise.all(["references", "citations"].map(async (direction) => {
            const relationshipParams = new URLSearchParams(params);
            relationshipParams.set("direction", direction);
            const relationshipResponse = await fetch(`/api/relationships?${relationshipParams}`, { signal: controller.signal, cache: "no-store" });
            const relationshipBody = await relationshipResponse.json();
            if (!relationshipResponse.ok) throw new Error(relationshipBody.error ?? "Relationships are unavailable.");
            return relationshipBody as RelationshipResponse;
          }));
          setReferences(values[0]);
          setCitations(values[1]);
          setRelationshipError(null);
        } catch (reason) {
          if (controller.signal.aborted) return;
          setRelationshipError(reason instanceof Error ? reason.message : "Relationships are unavailable.");
        }
        try {
          const values = await Promise.all((["references", "citations"] as const).map(async (direction) => {
            const evidenceParams = new URLSearchParams({ workId: data.publication.id, direction, limit: "24", offset: "0" });
            const evidenceResponse = await fetch(`/api/citation-evidence?${evidenceParams}`, { signal: controller.signal, cache: "no-store" });
            const evidenceBody = await evidenceResponse.json();
            if (!evidenceResponse.ok) throw new Error(evidenceBody.error ?? "Citation evidence is unavailable.");
            return evidenceBody as CitationEvidenceResponse;
          }));
          setCitationEvidence({ references: values[0], citations: values[1] });
          setCitationEvidenceError(null);
        } catch (reason) {
          if (controller.signal.aborted) return;
          setCitationEvidence(null);
          setCitationEvidenceError(reason instanceof Error ? reason.message : "Citation evidence is unavailable.");
        }
      } catch (reason) {
        if (controller.signal.aborted) return;
        setError(reason instanceof Error ? reason.message : "Publication or relationships could not be loaded.");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    };
    void load();
    return () => controller.abort();
  }, [identifier]);

  const yearCounts = useMemo(() => {
    const counts = new Map<number, number>();
    for (const work of [...(references?.works ?? []), ...(citations?.works ?? [])]) {
      if (work.year !== null) counts.set(work.year, (counts.get(work.year) ?? 0) + 1);
    }
    return [...counts].sort(([a], [b]) => a - b);
  }, [citations, references]);

  const relationshipList = (data: RelationshipResponse | null, label: string) => {
    if (!data) return <p className="profile-empty">{relationshipError ?? `${label} are unavailable for this lookup.`}</p>;
    if (!data.works.length) return <p className="profile-empty">No {label.toLowerCase()} were returned in this indexed scope. This does not establish that none exist.</p>;
    return <>
      <p className="profile-scope">Showing {data.works.length} of {data.total ?? "an unknown number of"} {label.toLowerCase()} from {data.source}{data.datasetReleaseId ? `, release ${data.datasetReleaseId}` : " live provider lookup"}.</p>
      <ul className="profile-work-list">{data.works.map((work) => <li key={work.id}><a href={`/paper/${encodeURIComponent(work.id)}`}>{work.title}</a><span>{work.year ?? "Year unknown"}{work.doi ? ` · ${work.doi}` : ""}</span></li>)}</ul>
    </>;
  };

  return <main className="paper-profile">
    <a className="profile-back" href="/">← Back to citation explorer</a>
    {loading && !profile ? <p role="status">Loading publication…</p> : null}
    {error ? <section className="profile-error" role="alert"><h1>Publication unavailable</h1><p>{error}</p><p>Check the identifier or return to search. No publication record was inferred.</p></section> : null}
    {profile ? <>
      <header className="profile-header">
        <p className="profile-eyebrow">PUBLICATION PROFILE · {profile.publication.type ?? "Type unavailable"}</p>
        <h1>{profile.publication.title}</h1>
        <p className="profile-authors">{profile.publication.authors.length ? profile.publication.authors.join(", ") : "Author information unavailable"}</p>
        <p className="profile-venue">{[profile.publication.venue, profile.publication.publicationDate ? publicationDate(profile.publication.publicationDate) : profile.publication.year ?? "Year unavailable"].filter(Boolean).join(" · ")}</p>
        <p className="profile-provenance">Retrieved {new Date(profile.retrievedAt).toLocaleString()} from {profile.source}. {profile.datasetReleaseId ? `Indexed release ${profile.datasetReleaseId}.` : "Live provider record; no dataset release is attached."}</p>
      </header>
      <nav className="profile-tabs" aria-label="Publication profile sections">{tabs.map((item) => <button type="button" key={item} onClick={() => setTabOverride(item)} aria-current={tab === item ? "page" : undefined}>{item}</button>)}</nav>
      <section className="profile-content" aria-live="polite">
        {tab === "Overview" ? <>
          <div className="profile-grid"><article><h2>Identifiers</h2><dl>{profile.publication.identifiers.length ? profile.publication.identifiers.map(({ provider, value }) => <div key={`${provider}:${value}`}><dt>{provider}</dt><dd>{value}</dd></div>) : <dt>No provider identifiers were returned.</dt>}{profile.publication.doi && !profile.publication.identifiers.some((item) => item.provider === "doi") ? <div><dt>DOI</dt><dd>{profile.publication.doi}</dd></div> : null}</dl></article>
            <article><h2>Availability and status</h2><dl><div><dt>Open access</dt><dd>{profile.publication.openAccess === null ? "Unknown" : profile.publication.openAccess ? "Yes" : "No"}</dd></div><div><dt>Retraction status</dt><dd>{profile.publication.retracted === null ? "Unknown" : profile.publication.retracted ? "Retracted" : "Not marked retracted by source"}</dd></div><div><dt>Abstract</dt><dd>{profile.publication.abstract ? "Available from source" : "Unavailable from source"}</dd></div><div><dt>Topics</dt><dd>{profile.publication.topics.length ? profile.publication.topics.join(", ") : "Unavailable from source"}</dd></div></dl></article></div>
          <article className="profile-abstract"><h2>Abstract</h2><p>{profile.publication.abstract ?? "No abstract was supplied by the source for this work."}</p></article>
          <article><h2>Source coverage and provenance</h2><p>Metadata fields are from {profile.source}. The record identifier is {profile.publication.id}. Retrieved {new Date(profile.retrievedAt).toLocaleString()}{profile.datasetReleaseId ? ` in release ${profile.datasetReleaseId}` : "; this live lookup has no dataset release"}. Relationship totals below distinguish provider counts from records returned in the current lookup scope.</p><p>Coverage by field: title observed; publication date {profile.publication.publicationDate ? "observed" : "unavailable"}; type {profile.publication.type ? "observed" : "unavailable"}; venue {profile.publication.venue ? "observed" : "unavailable"}; identifiers {profile.publication.identifiers.length || profile.publication.doi ? "observed" : "unavailable"}; abstract {profile.publication.abstract ? "observed" : "unavailable"}; author list {profile.publication.authors.length ? "observed" : "unavailable"}; topic list {profile.publication.topics.length ? "observed" : "unavailable"}; access status {profile.publication.openAccess === null ? "unavailable" : "observed"}; retraction status {profile.publication.retracted === null ? "unavailable" : "observed"}.</p></article>
        </> : null}
        {tab === "References" ? <><h2>References</h2>{relationshipList(references, "References")}</> : null}
        {tab === "Citing works" ? <><h2>Citing works</h2>{relationshipList(citations, "Citing works")}</> : null}
        {tab === "Citation evidence" ? <>
          <h2>Provider evidence and unresolved references</h2>
          <p className="profile-scope">Canonical edges below are supported by the listed provider and release records. Release totals are corpus-wide and do not describe this work alone. An empty evidence list means no supporting record is stored in the listed scope; it does not establish that no citation exists.</p>
          {!citationEvidence ? <p className="profile-empty">{citationEvidenceError ?? "Citation evidence is unavailable for this lookup."}</p> : <>
            {citationEvidence.references.source === "unavailable" && citationEvidence.citations.source === "unavailable" ? <p className="profile-empty">The indexed evidence service is not configured for this lookup.</p> : null}
            <EvidenceDirection title="References" data={citationEvidence.references} />
            <EvidenceDirection title="Citing works" data={citationEvidence.citations} />
          </>}
        </> : null}
        {tab === "Timeline" ? <><h2>Publication and observed relationship years</h2><p className="profile-scope">Years use the publication year for this work and the relationship records returned in the current lookups only. Counts are not corpus-wide.</p><ul className="profile-timeline"><li><strong>{profile.publication.year ?? "Year unknown"}</strong><span>This publication</span></li>{yearCounts.length ? yearCounts.map(([year, count]) => <li key={year}><strong>{year}</strong><span>{count} returned reference or citing-work records</span></li>) : <li>No relationship publication years are available in the returned scope.</li>}</ul></> : null}
        {tab === "Metrics" ? <><h2>Relationship metrics</h2><dl className="profile-metrics"><div><dt>Provider-reported cited-by count</dt><dd>{profile.publication.providerCitedByCount ?? "Unavailable"}</dd></div><div><dt>Citing works returned in current lookup</dt><dd>{citations ? `${citations.works.length} of ${citations.total ?? "unknown total"}` : "Unavailable"}</dd></div><div><dt>References returned in current lookup</dt><dd>{references ? `${references.works.length} of ${references.total ?? "unknown total"}` : "Unavailable"}</dd></div></dl><p className="profile-scope">Provider counts and observed indexed relationship rows are distinct measures. Returned records are capped by the current lookup limit of 24.</p>{relationshipError ? <p className="profile-empty">{relationshipError}</p> : null}</> : null}
      </section>
    </> : null}
  </main>;
}
