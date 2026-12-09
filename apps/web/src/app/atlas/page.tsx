/* eslint @next/next/no-html-link-for-pages: "off" -- static Worker routes serve these profile URLs. */
"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";

type Projection = {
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

type Point = {
  workId: string;
  title: string;
  doi: string | null;
  year: number | null;
  type: string | null;
  sourceTopics: string[];
  x: number;
  y: number;
};

type AtlasResponse = {
  available: boolean;
  reason?: string;
  generatedAt?: string;
  projection?: Projection;
  projections: Projection[];
  sourceTopics?: string[];
  returnedPoints?: number;
  points?: Point[];
};

type Filters = { q: string; topic: string; from_year: string; to_year: string; publication_type: string; open_access: string };
const EMPTY_FILTERS: Filters = { q: "", topic: "", from_year: "", to_year: "", publication_type: "", open_access: "" };
const PALETTE = ["#52796f", "#c06c45", "#5976a8", "#9b6eaa", "#b38b28", "#3d8790", "#b55367", "#668b3c"];
const number = (value: number | null | undefined) => value === null || value === undefined ? "Unknown" : new Intl.NumberFormat().format(value);

export default function SemanticAtlasPage() {
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState<Filters>(EMPTY_FILTERS);
  const [projectionId, setProjectionId] = useState("");
  const [data, setData] = useState<AtlasResponse | null>(null);
  const [selected, setSelected] = useState<Point | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const controller = new AbortController();
    const params = new URLSearchParams();
    if (projectionId) params.set("projection_id", projectionId);
    for (const [key, value] of Object.entries(appliedFilters)) if (value) params.set(key, value);
    params.set("limit", "2000");
    fetch(`/api/atlas?${params}`, { cache: "no-store", signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error("Atlas data could not be loaded from the indexed release.");
        return response.json() as Promise<AtlasResponse>;
      })
      .then((result) => {
        setData(result);
        setError("");
        setSelected((current) => current && !(result.points ?? []).some((point) => point.workId === current.workId) ? null : current);
      })
      .catch((reason: unknown) => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Atlas data could not be loaded."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [appliedFilters, projectionId]);

  const points = useMemo(() => data?.points ?? [], [data?.points]);
  const topics = useMemo(() => data?.sourceTopics ?? [...new Set(points.flatMap((point) => point.sourceTopics))].sort(), [data?.sourceTopics, points]);
  const colors = useMemo(() => new Map(topics.map((topic, index) => [topic, PALETTE[index % PALETTE.length]])), [topics]);
  const extent = useMemo(() => {
    if (!points.length) return { minX: 0, maxX: 1, minY: 0, maxY: 1 };
    return {
      minX: Math.min(...points.map((point) => point.x)), maxX: Math.max(...points.map((point) => point.x)),
      minY: Math.min(...points.map((point) => point.y)), maxY: Math.max(...points.map((point) => point.y)),
    };
  }, [points]);
  const selectedProjection = data?.projection;

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setLoading(true);
    setSelected(null);
    setAppliedFilters({ ...filters });
  }

  return <main className="atlas-page">
    <a className="atlas-back" href="/">← Citation explorer</a>
    <header className="atlas-header">
      <div><p className="atlas-eyebrow">EMBEDDING PROJECTION</p><h1>Semantic atlas</h1>
        <p>Explore a reproducible two-dimensional projection of versioned work embeddings. Nearby points indicate proximity in this projection; they do not establish citations or scientific relationships.</p></div>
    </header>

    <section className="atlas-toolbar" aria-label="Atlas controls">
      <label>Projection
        <select value={projectionId || selectedProjection?.id || ""} onChange={(event) => { setLoading(true); setSelected(null); setProjectionId(event.target.value); }} disabled={!data?.projections.length}>
          {data?.projections.map((projection) => <option key={projection.id} value={projection.id}>{projection.datasetReleaseId.slice(0, 28)} · {projection.modelId} · {projection.method.toUpperCase()}</option>)}
        </select>
      </label>
      <form onSubmit={apply} className="atlas-filters">
        <label>Search works<input value={filters.q} maxLength={240} placeholder="Title or abstract" onChange={(event) => setFilters({ ...filters, q: event.target.value })} /></label>
        <label>Source topic<select value={filters.topic} onChange={(event) => setFilters({ ...filters, topic: event.target.value })}><option value="">All topics</option>{topics.map((topic) => <option key={topic} value={topic}>{topic}</option>)}</select></label>
        <label>From year<input inputMode="numeric" pattern="[0-9]{4}" maxLength={4} value={filters.from_year} onChange={(event) => setFilters({ ...filters, from_year: event.target.value })} /></label>
        <label>To year<input inputMode="numeric" pattern="[0-9]{4}" maxLength={4} value={filters.to_year} onChange={(event) => setFilters({ ...filters, to_year: event.target.value })} /></label>
        <label>Publication type<input maxLength={40} value={filters.publication_type} onChange={(event) => setFilters({ ...filters, publication_type: event.target.value })} placeholder="article" /></label>
        <label>Open access<select value={filters.open_access} onChange={(event) => setFilters({ ...filters, open_access: event.target.value })}><option value="">Any</option><option value="true">Yes</option><option value="false">No</option></select></label>
        <button type="submit">Apply filters</button>
      </form>
    </section>

    {loading && <p role="status" className="atlas-message">Loading projection…</p>}
    {error && <p role="alert" className="atlas-message">{error}</p>}
    {!loading && !error && data && !data.available && <p className="atlas-message">{data.reason ?? "No atlas projection is available."} Generate one for a published release with `project-semantic-atlas`.</p>}
    {!loading && !error && data?.available && selectedProjection && <>
      <section className="atlas-provenance" aria-label="Projection provenance">
        <div><span>Dataset release</span><strong>{selectedProjection.datasetReleaseId}</strong></div>
        <div><span>Embedding space</span><strong>{selectedProjection.modelId} · {selectedProjection.adapterId}</strong><small>{selectedProjection.modelRevision} / {selectedProjection.adapterRevision}</small></div>
        <div><span>Projection</span><strong>{selectedProjection.method.toUpperCase()} · {selectedProjection.dimension} dimensions</strong><small>{selectedProjection.representation}; {selectedProjection.modelLicense}</small></div>
        <div><span>Coverage</span><strong>{number(selectedProjection.projectedEmbeddings)} projected / {number(selectedProjection.availableEmbeddings)} embedded</strong><small>{number(selectedProjection.missingEmbeddingCount)} missing of {number(selectedProjection.releaseWorkCount)} release works</small></div>
        <div><span>Configuration</span><strong>Seed {String(selectedProjection.parameters.seed ?? "unknown")}; max {number(Number(selectedProjection.parameters.maxPoints))}</strong><small>Generated {new Date(selectedProjection.generatedAt).toLocaleString()}</small></div>
      </section>
      <p className="atlas-scope">Showing {number(data.returnedPoints)} points from at most 2,000 matching projected works. Missing embedding counts are unknown when the release manifest does not report its normalized record count.</p>
      <div className="atlas-layout">
        <section className="atlas-plot-section" aria-label="Semantic projection plot">
          <p className="atlas-topic-note">Colors identify source-assigned topics. No algorithmic clusters are calculated or presented.</p>
          {topics.length > 0 && <ul className="atlas-legend" aria-label="Source topic legend">{topics.slice(0, 16).map((topic) => <li key={topic}><span style={{ backgroundColor: colors.get(topic) }} />{topic}</li>)}</ul>}
          <div className="atlas-plot" role="group" aria-label={`PCA projection with ${points.length} work points`}>
            {points.map((point) => {
              const x = 4 + (extent.maxX === extent.minX ? 48 : (point.x - extent.minX) / (extent.maxX - extent.minX) * 92);
              const y = 4 + (extent.maxY === extent.minY ? 48 : (extent.maxY - point.y) / (extent.maxY - extent.minY) * 92);
              const topic = point.sourceTopics[0];
              return <button type="button" key={point.workId} className={`atlas-point${selected?.workId === point.workId ? " selected" : ""}`} style={{ left: `${x}%`, top: `${y}%`, backgroundColor: colors.get(topic) ?? "#62736b" }} title={`${point.title}${topic ? ` · ${topic}` : ""}`} aria-label={`${point.title}, ${point.year ?? "year unknown"}${topic ? `, source topic ${topic}` : ""}`} onClick={() => setSelected(point)} />;
            })}
            {!points.length && <p className="atlas-empty">No projected works match these filters.</p>}
          </div>
          <div className="atlas-axis-labels"><span>Component 1</span><span>Component 2</span></div>
        </section>
        <aside className="atlas-selection" aria-live="polite">
          {selected ? <>
            <p className="atlas-eyebrow">SELECTED WORK</p><h2>{selected.title}</h2>
            <dl><div><dt>Year</dt><dd>{selected.year ?? "Unknown"}</dd></div><div><dt>Type</dt><dd>{selected.type ?? "Unknown"}</dd></div><div><dt>DOI</dt><dd>{selected.doi ?? "Not recorded"}</dd></div><div><dt>Source-assigned topics</dt><dd>{selected.sourceTopics.length ? selected.sourceTopics.join(", ") : "Not recorded"}</dd></div></dl>
            <a href={`/paper/${encodeURIComponent(selected.workId)}`}>Open publication profile</a>
            <a href={`/paper/${encodeURIComponent(selected.workId)}?tab=References`}>Open reference neighborhood</a>
            <a href={`/paper/${encodeURIComponent(selected.workId)}?tab=Citing%20works`}>Open citing-work neighborhood</a>
          </> : <p>Select a point to inspect its source metadata and citation neighborhoods.</p>}
        </aside>
      </div>
    </>}
  </main>;
}
