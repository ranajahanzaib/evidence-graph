"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

type Report = {
  generatedAt: string; available: boolean; reason?: string;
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
};

const number = (value: number | undefined) => value === undefined ? "Unknown" : new Intl.NumberFormat().format(value);
const date = (value?: string | null) => value ? new Date(value).toLocaleString() : "Not recorded";

export default function ObservatoryPage() {
  const [report, setReport] = useState<Report | null>(null);
  const [releaseId, setReleaseId] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    fetch(`/api/observatory${releaseId ? `?releaseId=${encodeURIComponent(releaseId)}` : ""}`, { cache: "no-store", signal: controller.signal })
      .then(async (response) => { if (!response.ok) throw new Error("Release metrics could not be loaded."); return response.json() as Promise<Report>; })
      .then((data) => { setReport(data); setError(""); })
      .catch((reason: unknown) => { if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : "Release metrics could not be loaded."); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [releaseId]);

  const download = () => {
    if (!report) return;
    const blob = new Blob([JSON.stringify(report, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url; anchor.download = `evidencegraph-quality-${report.release?.id ?? "unavailable"}.json`;
    anchor.click(); URL.revokeObjectURL(url);
  };

  return <main className="observatory-page">
    <a className="skip-link" href="#observatory-content">Skip to observatory</a>
    <header className="observatory-header"><div><Link href="/">evidencegraph</Link><span> / Corpus observatory</span><h1>Corpus observatory</h1>
      <p>Release-scoped metadata coverage and data quality. Counts describe this indexed release and do not estimate coverage of the full literature.</p></div>
      <button type="button" onClick={download} disabled={!report}>Download quality report</button></header>
    <section id="observatory-content" className="observatory-content" aria-live="polite" tabIndex={-1}>
      {loading && <p role="status">Loading release metrics…</p>}
      {error && <p role="alert">{error}</p>}
      {!loading && report && <>
        {report.releases.length > 0 && <label className="observatory-release">Dataset release
          <select value={releaseId || report.release?.id || ""} onChange={(event) => { setLoading(true); setReport(null); setReleaseId(event.target.value); }}>
            {report.releases.map((release) => <option key={release.id} value={release.id}>{release.source} · {release.sourceRelease ?? release.id} · {date(release.publishedAt)}</option>)}
          </select>
        </label>}
        {!report.available || !report.release ? <p className="observatory-empty">{report.reason ?? "No published dataset release is available."}</p> : <>
          <div className="observatory-scope"><strong>{report.release.source}</strong><span>Release {report.release.sourceRelease ?? report.release.id}</span><span>Retrieved {date(report.release.retrievedAt)}</span><span>Published {date(report.release.publishedAt)}</span><span>Report generated {date(report.generatedAt)}</span></div>
          <div className="observatory-metrics">{Object.entries(report.counts ?? {}).map(([label, value]) => <article key={label}><span>{label.replaceAll(/([A-Z])/g, " $1")}</span><strong>{number(value)}</strong><small>in this indexed release</small></article>)}</div>
          <section className="observatory-section"><h2>Metadata completeness</h2><p>Observed means the field is present for a work in this release. Missing values are not counted as observed zeros.</p><div className="observatory-table-wrap"><table><thead><tr><th>Field</th><th>Observed</th><th>Missing</th><th>Release works</th></tr></thead><tbody>{(report.fieldCoverage ?? []).map((field) => <tr key={field.field}><th scope="row">{field.field}</th><td>{number(field.observed)}</td><td>{number(field.missing)}</td><td>{number(field.scope)}</td></tr>)}</tbody></table></div></section>
          <CoverageSection title="Coverage by publication year" rows={report.byYear ?? []} />
          <CoverageSection title="Coverage by publication type" rows={report.byPublicationType ?? []} />
          <section className="observatory-section"><h2>Identifiers by provider</h2><p>Identifier counts are release scoped. Field level provider coverage is {report.metadataProviderCoverage?.status ?? "unknown"}: {report.metadataProviderCoverage?.reason ?? "No provenance detail recorded."}</p><ul>{(report.providerCoverage ?? []).map((item, index) => <li key={`${item.provider}-${index}`}>{item.provider ?? "Unknown provider"}: {number(item.identifiers)} identifiers</li>)}</ul></section>
          <section className="observatory-section"><h2>Identity resolution</h2><ul>{(report.identityResolution ?? []).map((item, index) => <li key={`${item.status}-${index}`}>{item.status ?? "Unspecified status"}: {number(item.identifiers)} identifiers</li>)}</ul></section>
          <section className="observatory-details"><article><h2>Validation</h2>{Object.entries(report.validation ?? {}).map(([key, value]) => <p key={key}>{key}: {value === null || value === undefined ? "Not recorded" : typeof value === "number" ? number(value) : JSON.stringify(value)}</p>)}</article><article><h2>Licensing and embeddings</h2><p>Data license: {report.licensing?.dataLicense ?? "Not recorded"}</p><p>Source release: {report.licensing?.sourceRelease ?? "Not recorded"}</p><p>Embeddings: {report.embeddings?.status ?? "Unknown"} — {report.embeddings?.reason ?? "No status recorded."}</p></article></section>
        </>}
      </>}
    </section>
  </main>;
}

function CoverageSection({ title, rows }: { title: string; rows: Array<{ value: string; works: number; fields: Record<string, number> }> }) {
  const keys = ["doi", "abstract", "publicationYear", "venue", "authors", "topics"];
  return <section className="observatory-section"><h2>{title}</h2><div className="observatory-table-wrap"><table><thead><tr><th>Group</th><th>Works</th>{keys.map((key) => <th key={key}>{key}</th>)}</tr></thead><tbody>{rows.map((row) => <tr key={row.value}><th scope="row">{row.value}</th><td>{number(row.works)}</td>{keys.map((key) => <td key={key}>{number(row.fields[key])}</td>)}</tr>)}</tbody></table></div></section>;
}
