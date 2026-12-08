import { deriveGraphAnalytics, type AnalyticsWork } from "./graph-analytics";

export type ExportWork = AnalyticsWork & {
  sourceId?: string;
  doi: string | null;
  type: string | null;
  providerCitedByCount: number | null;
  authors: string[];
  topics?: string[];
  venue: string | null;
  openAccess: boolean | null;
  retracted: boolean | null;
};

export type ExportProvenance = {
  source: string;
  query: string;
  retrievedAt: string | null;
  datasetReleaseId: string | null;
  graphScope: string;
  filters: string;
  selectedWorkId: string | null;
};

export type ExportArtifact = {
  filename: string;
  mimeType: string;
  content: string;
};

export const MAX_EXPORT_WORKS = 250;
export const MAX_EXPORT_EDGES = 10_000;
export const MAX_EXPORT_BYTES = 10 * 1024 * 1024;
const licensingNote = "Bibliographic metadata and identifiers only. Abstracts and full text are excluded; consult the listed source for applicable licensing terms.";
const relationshipNote = "Provider-reported cited-by totals are separate from visible graph edge counts. Exported citation edges are directed from citing work to cited work and include only records in this export.";

function artifact(filename: string, mimeType: string, content: string): ExportArtifact | null {
  if (new TextEncoder().encode(content).byteLength > MAX_EXPORT_BYTES) return null;
  return { filename, mimeType, content };
}

function escapeBib(value: string) {
  const escaped: Record<string, string> = {
    "\\": "\\textbackslash{}", "{": "\\{", "}": "\\}", "&": "\\&",
    "%": "\\%", "$": "\\$", "#": "\\#", "_": "\\_",
    "~": "\\textasciitilde{}", "^": "\\textasciicircum{}",
  };
  return value.replace(/[\\{}&%$#_~^]/g, (character) => escaped[character]);
}

function escapeXml(value: string) {
  return value.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\uFFFE\uFFFF]/g, "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&apos;");
}

function csv(value: unknown) {
  const text = (value === null || value === undefined ? "Unavailable" : String(value)).replace(/[\r\n]+/g, " ");
  const safeText = typeof value === "string" && /^[\s]*[=+@-]/.test(text) ? `'${text}` : text;
  return `"${safeText.replaceAll('"', '""')}"`;
}

function ris(value: string) {
  return value.replace(/[\r\n]+/g, " ");
}

export function exportEdges(works: ExportWork[]) {
  const ids = new Set(works.map((work) => work.id));
  const edges: Array<{ source: string; target: string }> = [];
  for (const work of works) {
    for (const target of new Set(work.referencedWorks)) {
      if (!ids.has(target) || target === work.id) continue;
      edges.push({ source: work.id, target });
      if (edges.length > MAX_EXPORT_EDGES) return edges;
    }
  }
  return edges;
}

function estimatedWorkBytes(works: ExportWork[]) {
  let size = 0;
  for (const work of works) {
    size += work.id.length + work.title.length + (work.sourceId?.length ?? 0) + (work.doi?.length ?? 0)
      + (work.type?.length ?? 0) + (work.venue?.length ?? 0) + 1200;
    for (const author of work.authors) size += author.length;
    for (const topic of work.topics ?? []) size += topic.length;
    for (const reference of work.referencedWorks) {
      size += reference.length;
      if (size > MAX_EXPORT_BYTES) return size;
    }
    if (size > MAX_EXPORT_BYTES) return size;
  }
  return size;
}

function exportWorkFields(work: ExportWork) {
  return {
    id: work.id,
    sourceId: work.sourceId ?? null,
    doi: work.doi,
    title: work.title,
    year: work.year,
    type: work.type,
    providerCitedByCount: work.providerCitedByCount,
    authors: work.authors,
    topics: work.topics ?? null,
    venue: work.venue,
    openAccess: work.openAccess,
    retracted: work.retracted,
    referencedWorks: work.referencedWorks,
  };
}

function exportMetadata(provenance: ExportProvenance) {
  return {
    generatedAt: new Date().toISOString(),
    source: provenance.source,
    query: provenance.query,
    retrievedAt: provenance.retrievedAt,
    datasetReleaseId: provenance.datasetReleaseId,
    filters: provenance.filters,
    graphScope: provenance.graphScope,
    selectedWorkId: provenance.selectedWorkId,
    licensing: licensingNote,
  };
}

function csvProvenance(provenance: ExportProvenance, generatedAt: string) {
  return [generatedAt, provenance.source, provenance.query, provenance.retrievedAt, provenance.datasetReleaseId,
    provenance.filters, provenance.graphScope, provenance.selectedWorkId, licensingNote,
    "Directed citation edge: citing work ID to cited work ID; both endpoints must be in this export.",
    "Provider-reported cited-by count is separate from exported edge count."];
}

function csvRows(headers: string[], rows: unknown[][], provenance: ExportProvenance) {
  const generatedAt = new Date().toISOString();
  const metaHeaders = ["generated_at", "source", "query", "retrieved_at", "dataset_release_id", "filters", "graph_scope", "selected_work_id", "licensing", "citation_edge_definition", "provider_cited_by_count_definition"];
  const prefix = csvRowsHeader([...metaHeaders, ...headers]);
  return [prefix, ...rows.map((row) => [...csvProvenance(provenance, generatedAt), ...row].map(csv).join(","))].join("\n");
}

function csvRowsHeader(headers: string[]) {
  return headers.map(csv).join(",");
}

function cslType(type: string | null): string | undefined {
  switch (type?.toLowerCase()) {
    case "article": return "article-journal";
    case "book": return "book";
    case "dataset": return "dataset";
    case "preprint": return "manuscript";
    case "report": return "report";
    case "thesis": return "thesis";
    default: return undefined;
  }
}

export function createExportArtifact(
  format: string,
  works: ExportWork[],
  provenance: ExportProvenance,
): ExportArtifact | null {
  if (works.length > MAX_EXPORT_WORKS) return null;
  if (estimatedWorkBytes(works) > MAX_EXPORT_BYTES) return null;
  const edges = exportEdges(works);
  if (edges.length > MAX_EXPORT_EDGES) return null;
  const metadata = exportMetadata(provenance);
  const graph = {
    schemaVersion: 1,
    provenance: metadata,
    definitions: {
      citationEdge: "Directed edge from a citing work to a cited work, observed in the source records and with both endpoints in this export.",
      providerCitedByCount: "Provider-reported total; not the number of edges included in this export.",
      scope: "Works are the currently visible graph records. References to works outside this set are not exported as edges.",
    },
    works: works.map(exportWorkFields),
    edges,
  };
  const base = "evidencegraph";
  if (format === "graph-json") return artifact(`${base}-graph.json`, "application/json;charset=utf-8", JSON.stringify(graph, null, 2));
  if (format === "csl-json") {
    const records = works.map((work) => ({
      id: work.id,
      ...(cslType(work.type) ? { type: cslType(work.type) } : {}),
      ...(work.type && !cslType(work.type) ? { genre: work.type } : {}),
      title: work.title,
      author: work.authors.map((literal) => ({ literal })),
      ...(work.year !== null ? { issued: { "date-parts": [[work.year]] } } : {}),
      ...(work.doi ? { DOI: work.doi } : {}),
      ...(work.sourceId ? { URL: work.sourceId } : {}),
      ...(work.venue ? { "container-title": work.venue } : {}),
      note: `Source: ${metadata.source}; query: ${metadata.query}; retrieved: ${metadata.retrievedAt ?? "unavailable"}; generated: ${metadata.generatedAt}; release: ${metadata.datasetReleaseId ?? "unavailable"}; filters: ${metadata.filters}; scope: ${metadata.graphScope}; selected: ${metadata.selectedWorkId ?? "unavailable"}; provider citations: ${work.providerCitedByCount ?? "unavailable"}; type: ${work.type ?? "unavailable"}; topics: ${work.topics?.join("; ") ?? "unavailable"}; open access: ${work.openAccess ?? "unavailable"}; retracted: ${work.retracted ?? "unavailable"}. ${relationshipNote} ${licensingNote}`,
    }));
    return artifact(`${base}-references.csl.json`, "application/vnd.citationstyles.csl+json;charset=utf-8", JSON.stringify(records, null, 2));
  }
  if (format === "bibtex") {
    const records = works.map((work) => {
      const author = work.authors.map(escapeBib).join(" and ");
      const keyBase = `${work.authors[0]?.split(/\s+/).at(-1) ?? "work"}${work.year ?? "nd"}${work.id.split("/").at(-1) ?? ""}`.replace(/[^A-Za-z0-9:_-]/g, "_");
      const entryType = work.type?.toLowerCase() === "article" ? "article"
        : work.type?.toLowerCase() === "book" ? "book"
          : work.type?.toLowerCase() === "report" ? "techreport"
            : work.type?.toLowerCase() === "preprint" ? "unpublished" : "misc";
      const venueField = entryType === "article" ? "journal"
        : entryType === "book" ? "publisher"
          : entryType === "techreport" ? "institution" : "howpublished";
      const fields = [
        ["title", work.title], ["author", author || null], ["year", work.year],
        [venueField, work.venue], ["doi", work.doi],
        ["note", `Source ID: ${work.sourceId ?? work.id}; source: ${provenance.source}; query: ${provenance.query}; retrieved: ${provenance.retrievedAt ?? "unavailable"}; generated: ${metadata.generatedAt}; release: ${provenance.datasetReleaseId ?? "unavailable"}; scope: ${provenance.graphScope}; filters: ${provenance.filters}; selected: ${provenance.selectedWorkId ?? "unavailable"}; reported type: ${work.type ?? "unavailable"}; provider citations: ${work.providerCitedByCount ?? "unavailable"}. ${relationshipNote} ${licensingNote}`],
      ].filter((entry): entry is [string, string | number] => entry[1] !== null && entry[1] !== undefined && entry[1] !== "");
      return `@${entryType}{${keyBase},\n${fields.map(([name, value]) => `  ${name} = {${escapeBib(String(value))}}`).join(",\n")}\n}`;
    });
    return artifact(`${base}-references.bib`, "application/x-bibtex;charset=utf-8", records.join("\n\n"));
  }
  if (format === "ris") {
    const records = works.map((work) => [
      "TY  - GEN", ...work.authors.map((name) => `AU  - ${ris(name)}`),
      `TI  - ${ris(work.title)}`, ...(work.year !== null ? [`PY  - ${work.year}`] : []),
      ...(work.venue ? [`JO  - ${ris(work.venue)}`] : []), ...(work.doi ? [`DO  - ${ris(work.doi)}`] : []),
      ...(work.type ? [`M3  - ${ris(work.type)}`] : []),
      `ID  - ${ris(work.id)}`, ...(work.sourceId ? [`UR  - ${ris(work.sourceId)}`] : []), `N1  - Source: ${ris(provenance.source)}; query: ${ris(provenance.query)}; retrieved: ${provenance.retrievedAt ?? "unavailable"}; generated: ${metadata.generatedAt}; release: ${provenance.datasetReleaseId ?? "unavailable"}; scope: ${ris(provenance.graphScope)}; filters: ${ris(provenance.filters)}; selected: ${ris(provenance.selectedWorkId ?? "unavailable")}; ${relationshipNote} ${licensingNote}`,
      "ER  - ",
    ].join("\n"));
    return artifact(`${base}-references.ris`, "application/x-research-info-systems;charset=utf-8", records.join("\n\n"));
  }
  const nodeHeaders = ["id", "source_id", "doi", "title", "year", "type", "authors", "venue", "topics", "provider_cited_by_count", "open_access", "retracted", "referenced_work_ids"];
  const nodeRows = works.map((work) => [work.id, work.sourceId, work.doi, work.title, work.year, work.type,
    work.authors.join("; "), work.venue, work.topics?.join("; "), work.providerCitedByCount,
    work.openAccess, work.retracted, work.referencedWorks.join("; ")]);
  if (format === "nodes-csv") return artifact(`${base}-nodes.csv`, "text/csv;charset=utf-8", csvRows(nodeHeaders, nodeRows, provenance));
  if (format === "edges-csv") return artifact(`${base}-edges.csv`, "text/csv;charset=utf-8", csvRows(["citing_work_id", "cited_work_id"], edges.map((edge) => [edge.source, edge.target]), provenance));
  if (format === "graphml") {
    const graphKeys = ["generatedAt", "source", "query", "retrievedAt", "datasetReleaseId", "filters", "graphScope", "selectedWorkId", "licensing", "citationEdgeDefinition", "providerCountDefinition"] as const;
    const nodeKeys = [
      ["workId", "Work ID", "string"], ["title", "Title", "string"], ["sourceId", "Source ID", "string"],
      ["doi", "DOI", "string"], ["year", "Publication year", "int"], ["type", "Document type", "string"],
      ["providerCitedByCount", "Provider reported citations", "long"], ["authors", "Authors", "string"],
      ["topics", "Topics", "string"], ["venue", "Venue", "string"], ["openAccess", "Open access", "boolean"],
      ["retracted", "Retraction status", "boolean"],
    ];
    const keyDefs = [
      ...graphKeys.map((key) => `  <key id="g_${key}" for="graph" attr.name="${key}" attr.type="string"/>`),
      ...nodeKeys.map(([id, title, type]) => `  <key id="n_${id}" for="node" attr.name="${title}" attr.type="${type}"/>`),
    ].join("\n");
    const graphValues: Record<typeof graphKeys[number], string> = {
      generatedAt: metadata.generatedAt,
      source: metadata.source,
      query: metadata.query,
      retrievedAt: metadata.retrievedAt ?? "unavailable",
      datasetReleaseId: metadata.datasetReleaseId ?? "unavailable",
      filters: metadata.filters,
      graphScope: metadata.graphScope,
      selectedWorkId: metadata.selectedWorkId ?? "unavailable",
      licensing: metadata.licensing,
      citationEdgeDefinition: "Directed citing work to cited work; only edges with both endpoints in this export are included.",
      providerCountDefinition: "Provider-reported cited-by totals are not counts of edges in this export.",
    };
    const graphMeta = graphKeys.map((key) => `    <data key="g_${key}">${escapeXml(graphValues[key])}</data>`).join("\n");
    const nodeIds = new Map(works.map((work, index) => [work.id, `n${index + 1}`]));
    const nodes = works.map((work) => {
      const attrs: Array<[string, string | number | boolean | null]> = [
        ["workId", work.id], ["title", work.title], ["sourceId", work.sourceId ?? null], ["doi", work.doi],
        ["year", work.year], ["type", work.type], ["providerCitedByCount", work.providerCitedByCount],
        ["authors", work.authors.join("; ") || null], ["topics", work.topics?.join("; ") || null],
        ["venue", work.venue], ["openAccess", work.openAccess], ["retracted", work.retracted],
      ];
      const data = attrs.filter(([, value]) => value !== null).map(([id, value]) => `      <data key="n_${id}">${escapeXml(String(value))}</data>`).join("\n");
      return `    <node id="${nodeIds.get(work.id)}">\n${data}\n    </node>`;
    }).join("\n");
    const graphEdges = edges.map((edge, index) => `    <edge id="e${index + 1}" source="${nodeIds.get(edge.source)}" target="${nodeIds.get(edge.target)}"/>`).join("\n");
    const content = `<?xml version="1.0" encoding="UTF-8"?>\n<graphml xmlns="http://graphml.graphdrawing.org/xmlns">\n${keyDefs}\n  <graph id="EvidenceGraph" edgedefault="directed">\n${graphMeta}\n${nodes}\n${graphEdges}\n  </graph>\n</graphml>`;
    return artifact(`${base}-graph.graphml`, "application/graphml+xml;charset=utf-8", content);
  }
  if (format === "gexf") {
    const meta = `<meta lastmodifieddate="${metadata.generatedAt.slice(0, 10)}"><creator>EvidenceGraph</creator><description>${escapeXml(`Source: ${metadata.source}; query: ${metadata.query}; retrieved: ${metadata.retrievedAt ?? "unavailable"}; generated: ${metadata.generatedAt}; release: ${metadata.datasetReleaseId ?? "unavailable"}; filters: ${metadata.filters}; scope: ${metadata.graphScope}; selected: ${metadata.selectedWorkId ?? "unavailable"}. Edges are directed from citing to cited works; provider citation counts are not exported edge counts. ${licensingNote}`)}</description></meta>`;
    const attributes = [
      ["workId", "Work ID", "string"], ["sourceId", "Source ID", "string"], ["doi", "DOI", "string"],
      ["year", "Publication year", "integer"], ["type", "Document type", "string"],
      ["providerCitedByCount", "Provider reported citations", "long"], ["authors", "Authors", "string"],
      ["topics", "Topics", "string"], ["venue", "Venue", "string"],
      ["openAccess", "Open access", "boolean"], ["retracted", "Retraction status", "boolean"],
    ];
    const nodeIds = new Map(works.map((work, index) => [work.id, `n${index + 1}`]));
    const nodes = works.map((work) => {
      const attrs: Array<[string, string | number | boolean | null]> = [
        ["workId", work.id], ["sourceId", work.sourceId ?? null], ["doi", work.doi], ["year", work.year],
        ["type", work.type], ["providerCitedByCount", work.providerCitedByCount],
        ["authors", work.authors.join("; ") || null], ["topics", work.topics?.join("; ") || null],
        ["venue", work.venue], ["openAccess", work.openAccess], ["retracted", work.retracted],
      ];
      const attvalues = attrs.filter(([, value]) => value !== null).map(([id, value]) => `<attvalue for="${id}" value="${escapeXml(String(value))}"/>`).join("");
      return `      <node id="${nodeIds.get(work.id)}" label="${escapeXml(work.title)}"><attvalues>${attvalues}</attvalues></node>`;
    }).join("\n");
    const graphEdges = edges.map((edge, index) => `      <edge id="e${index + 1}" source="${nodeIds.get(edge.source)}" target="${nodeIds.get(edge.target)}"/>`).join("\n");
    const attributeXml = attributes.map(([id, title, type]) => `<attribute id="${id}" title="${title}" type="${type}"/>`).join("");
    const content = `<?xml version="1.0" encoding="UTF-8"?>\n<gexf xmlns="http://gexf.net/1.3" version="1.3">\n  ${meta}\n  <graph defaultedgetype="directed" mode="static">\n    <attributes class="node" mode="static">${attributeXml}</attributes>\n    <nodes>\n${nodes}\n    </nodes>\n    <edges>\n${graphEdges}\n    </edges>\n  </graph>\n</gexf>`;
    return artifact(`${base}-graph.gexf`, "application/gexf+xml;charset=utf-8", content);
  }
  if (format === "analytics-json" || format === "analytics-csv") {
    if (!provenance.datasetReleaseId || works.length > MAX_EXPORT_WORKS) return null;
    const analytics = deriveGraphAnalytics(works);
    const definitions = {
      direction: "Citation edges run from citing work to cited work.",
      scope: "Only works and edges with both endpoints in the visible indexed graph are included.",
      pageRank: "Directed unweighted PageRank, damping 0.85, max 100 iterations.",
      betweenness: "Normalized directed unweighted Brandes centrality.",
      clustering: "Mean local coefficient on the undirected projection, among works with at least two neighbors.",
      communities: "Deterministic greedy modularity on the undirected projection; cross-community edges preserve direction.",
      citationAge: "Citing publication year minus cited publication year, where both years are available.",
      degreeAssortativity: "Pearson correlation between citing-work out-degree and cited-work in-degree.",
    };
    if (format === "analytics-json") return artifact(`${base}-analytics.json`, "application/json;charset=utf-8", JSON.stringify({ provenance: metadata, definitions, graph: analytics }, null, 2));
    const summary = [
      ["nodes", analytics.nodeCount, "Unique works in graph scope"],
      ["edges", analytics.edgeCount, "Distinct directed references with both endpoints in scope"],
      ["directed_density", analytics.density, "Edges divided by n times n minus 1"],
      ["weak_components", analytics.weakComponentCount, "Connected components after ignoring edge direction"],
      ["component_sizes", JSON.stringify(analytics.componentSizes), "Work counts per weak component, largest first"],
      ["community_sizes", JSON.stringify(analytics.communitySizes), "Work counts per greedy modularity community"],
      ["degree_distribution", JSON.stringify(analytics.degreeDistribution), "Work counts by total directed degree"],
      ["mean_citation_age", analytics.meanCitationAge, definitions.citationAge],
      ["median_citation_age", analytics.medianCitationAge, definitions.citationAge],
      ["citation_age_edge_coverage", analytics.citationAgeCoverage, "Edges with publication years on both endpoints"],
      ["chronology_anomalies", analytics.chronologyAnomalies, "Known-year edges with a citing year earlier than the cited year"],
      ["degree_assortativity", analytics.degreeAssortativity, definitions.degreeAssortativity],
      ["mean_local_clustering", analytics.clusteringMean, definitions.clustering],
      ["cross_community_edges", JSON.stringify(analytics.crossCommunityEdges), "Directed citation counts between computed communities"],
    ].map(([metric, value, definition]) => [metric, value, definition]);
    const perWork = analytics.nodes.map((node) => [`work:${node.id}`, node.pageRank, `PageRank; in=${node.inDegree}; out=${node.outDegree}; betweenness=${node.betweenness}; clustering=${node.clustering ?? "unavailable"}; community=${node.community}`]);
    return artifact(`${base}-analytics.csv`, "text/csv;charset=utf-8", csvRows(["metric", "value", "definition"], [...summary, ...perWork], provenance));
  }
  return null;
}
