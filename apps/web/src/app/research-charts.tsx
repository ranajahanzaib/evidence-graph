"use client";

import {
  BarChart3,
  GitBranch,
  Network,
  Route,
  ScanSearch,
  Users,
  Waves,
  Waypoints,
} from "lucide-react";
import type { ReactNode } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  DEFAULT_CITATION_PATH_LIMITS,
  findShortestCitationPath,
} from "./citation-paths";
import { deriveCitationRelationshipMetrics } from "./relationship-metrics";
import {
  deriveCitationFlows,
  detectCitationCommunities,
  type FlowDimension,
} from "./community-analysis";
import {
  derivePublicationComparison,
  type ComparisonWork,
} from "./publication-comparison";
import type { GraphAnalytics } from "./graph-analytics";

export type ChartWork = {
  id: string;
  title: string;
  year: number | null;
  providerCitedByCount: number | null;
  authors: string[];
  authorEntities?: Array<{ id: string | null; name: string }>;
  topics?: string[];
  venue: string | null;
  referencedWorks: string[];
  abstract: string | null;
};

export type ChartMode =
  | "network"
  | "timeline"
  | "flows"
  | "metadata"
  | "alluvial"
  | "textmap"
  | "distribution"
  | "relationships"
  | "paths"
  | "communities"
  | "analytics"
  | "comparison";

const modeDetails: { id: ChartMode; label: string; Icon: typeof Network }[] = [
  { id: "network", label: "Network", Icon: Network },
  { id: "timeline", label: "Timeline", Icon: GitBranch },
  { id: "flows", label: "Venue flows", Icon: Waves },
  { id: "metadata", label: "Evidence graph", Icon: Waypoints },
  { id: "alluvial", label: "Author · topic · venue", Icon: Waves },
  { id: "textmap", label: "Text map", Icon: ScanSearch },
  { id: "distribution", label: "Citations", Icon: BarChart3 },
  { id: "relationships", label: "Shared relationships", Icon: Waypoints },
  { id: "paths", label: "Citation paths", Icon: Route },
  { id: "communities", label: "Communities & flows", Icon: Users },
  { id: "analytics", label: "Graph metrics", Icon: BarChart3 },
  { id: "comparison", label: "Compare works", Icon: GitBranch },
];

const shortTitle = (title: string) =>
  title.length > 48 ? `${title.slice(0, 45)}…` : title;
const shortNodeLabel = (label: string) =>
  label.length > 27 ? `${label.slice(0, 24)}…` : label;

function ChartDataTable({
  label,
  headers,
  rows,
}: {
  label: string;
  headers: string[];
  rows: Array<Array<string | number>>;
}) {
  return (
    <details className="chart-data-alternative">
      <summary>{label}</summary>
      <div className="chart-data-scroll">
        <table>
          <caption>{label}</caption>
          <thead>
            <tr>
              {headers.map((header) => (
                <th scope="col" key={header}>
                  {header}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={index}>
                {row.map((value, cellIndex) =>
                  cellIndex === 0 ? (
                    <th scope="row" key={cellIndex}>
                      {value}
                    </th>
                  ) : (
                    <td key={cellIndex}>{value}</td>
                  ),
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export function WorkDataTable({
  works,
  selectedId,
  onSelect,
  label = "View publications and observed links as a table",
}: {
  works: ChartWork[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  label?: string;
}) {
  const ids = new Set(works.map((work) => work.id));
  return (
    <details className="chart-data-alternative">
      <summary>{label}</summary>
      <div className="chart-data-scroll">
        <table>
          <caption>
            Publications and observed citation links among {works.length}{" "}
            returned works
          </caption>
          <thead>
            <tr>
              <th scope="col">Publication</th>
              <th scope="col">Year</th>
              <th scope="col">Provider-reported citations</th>
              <th scope="col">Authors</th>
              <th scope="col">Assigned topics</th>
              <th scope="col">Venue metadata</th>
              <th scope="col">Observed outgoing links in this view</th>
              <th scope="col">Observed incoming links in this view</th>
            </tr>
          </thead>
          <tbody>
            {works.map((work) => (
              <tr key={work.id}>
                <th scope="row">
                  <button
                    type="button"
                    aria-pressed={work.id === selectedId}
                    onClick={() => onSelect(work.id)}
                  >
                    {work.title}
                  </button>
                </th>
                <td>{work.year ?? "Unavailable"}</td>
                <td>
                  {work.providerCitedByCount?.toLocaleString() ?? "Unavailable"}
                </td>
                <td>{work.authors.join(", ") || "Unavailable"}</td>
                <td>{work.topics?.join(", ") || "Unavailable"}</td>
                <td>{work.venue ?? "Unavailable"}</td>
                <td>
                  {work.referencedWorks.filter((id) => ids.has(id)).length}
                </td>
                <td>
                  {
                    works.filter((candidate) =>
                      candidate.referencedWorks.includes(work.id),
                    ).length
                  }
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function Timeline({
  works,
  selectedId,
  onSelect,
}: {
  works: ChartWork[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const dated = works.filter((work) => work.year !== null);
  if (dated.length < 2) {
    return (
      <ChartEmpty message="At least two returned works need publication years to draw a timeline." />
    );
  }
  const years = dated.map((work) => work.year!);
  const minYear = Math.min(...years);
  const maxYear = Math.max(...years);
  const span = Math.max(maxYear - minYear, 1);
  const positions = new Map<string, { x: number; y: number }>(
    dated.map(
      (work, index) =>
        [
          work.id,
          {
            x: 55 + ((work.year! - minYear) / span) * 770,
            y: 45 + ((index * 67) % 200),
          },
        ] as const,
    ),
  );
  const byId = new Map(dated.map((work) => [work.id, work] as const));
  const edges = dated.flatMap((work) =>
    work.referencedWorks.flatMap((targetId) => {
      const source = positions.get(work.id);
      const target = positions.get(targetId);
      return source && target ? [{ source, target }] : [];
    }),
  );
  const ticks = [
    ...new Set([minYear, Math.round((minYear + maxYear) / 2), maxYear]),
  ];
  return (
    <>
      <div className="chart-canvas">
        <svg
          viewBox="0 0 880 300"
          role="group"
          aria-labelledby="timeline-title"
          aria-describedby="timeline-desc"
        >
          <title id="timeline-title">
            Publication timeline with observed citation links
          </title>
          <desc id="timeline-desc">
            Returned papers are positioned by publication year. Lines show
            citation links only when both works are loaded.
          </desc>
          {ticks.map((year) => {
            const x = 55 + ((year - minYear) / span) * 770;
            return (
              <g key={year}>
                <line
                  x1={x}
                  y1="25"
                  x2={x}
                  y2="270"
                  className="chart-gridline"
                />
                <text
                  x={x}
                  y="290"
                  textAnchor="middle"
                  className="chart-axis-label"
                >
                  {year}
                </text>
              </g>
            );
          })}
          {edges.map(({ source, target }, index) => (
            <line
              key={index}
              x1={source.x}
              y1={source.y}
              x2={target.x}
              y2={target.y}
              className="chart-edge"
            />
          ))}
          {dated.map((work) => {
            const point = positions.get(work.id)!;
            const active = work.id === selectedId;
            return (
              <g
                key={work.id}
                className="chart-mark"
                role="button"
                tabIndex={0}
                aria-label={`${work.title}, ${work.year}`}
                onClick={() => onSelect(work.id)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    if (event.key === " ") event.preventDefault();
                    onSelect(work.id);
                  }
                }}
              >
                <title>{`${work.title} · ${work.year} · ${work.referencedWorks.filter((id) => byId.has(id)).length} observed links in this view`}</title>
                <circle
                  cx={point.x}
                  cy={point.y}
                  r={active ? 7 : 5}
                  className={active ? "chart-point selected" : "chart-point"}
                />
              </g>
            );
          })}
          {(() => {
            const activeWork = dated.find((w) => w.id === selectedId);
            if (!activeWork) return null;
            const point = positions.get(activeWork.id)!;
            return (
              <text
                x={point.x + 10}
                y={point.y - 9}
                className="chart-point-label"
                pointerEvents="none"
              >
                {shortTitle(activeWork.title)}
              </text>
            );
          })()}
        </svg>
      </div>
    </>
  );
}

function VenueFlows({ works }: { works: ChartWork[] }) {
  const byId = new Map(works.map((work) => [work.id, work]));
  const counts = new Map<string, { from: string; to: string; count: number }>();
  works.forEach((work) =>
    work.referencedWorks.forEach((targetId) => {
      const target = byId.get(targetId);
      if (!target || !work.venue || !target.venue) return;
      const key = `${work.venue}\u0000${target.venue}`;
      const current = counts.get(key) ?? {
        from: work.venue,
        to: target.venue,
        count: 0,
      };
      current.count += 1;
      counts.set(key, current);
    }),
  );
  const flows = [...counts.values()]
    .sort((a, b) => b.count - a.count)
    .slice(0, 9);
  if (!flows.length) {
    return (
      <ChartEmpty message="No observed citation links connect two returned works with venue metadata. Expand a citation neighborhood or broaden the search." />
    );
  }
  const leftNames = [...new Set(flows.map((flow) => flow.from))].slice(0, 9);
  const rightNames = [...new Set(flows.map((flow) => flow.to))].slice(0, 9);
  const yFor = (name: string, names: string[]) =>
    35 + names.indexOf(name) * (230 / Math.max(names.length - 1, 1));
  const max = Math.max(...flows.map((flow) => flow.count));
  return (
    <>
      <div className="chart-canvas">
        <svg
          viewBox="0 0 880 300"
          role="img"
          aria-labelledby="flow-title flow-desc"
        >
          <title id="flow-title">
            Observed citation flows between publication venues
          </title>
          <desc id="flow-desc">
            Each ribbon groups citations from a returned source work venue to a
            cited work venue. Ribbon width is proportional to observed citation
            count.
          </desc>
          <text x="25" y="18" className="chart-axis-label">
            Citing venue
          </text>
          <text x="855" y="18" textAnchor="end" className="chart-axis-label">
            Cited venue
          </text>
          {flows.map((flow, index) => {
            const y1 = yFor(flow.from, leftNames);
            const y2 = yFor(flow.to, rightNames);
            const width = 1.5 + (flow.count / max) * 6;
            return (
              <path
                key={`${flow.from}-${flow.to}-${index}`}
                d={`M 240 ${y1} C 390 ${y1}, 490 ${y2}, 640 ${y2}`}
                className="chart-flow"
                style={{ strokeWidth: width }}
              >
                <title>{`${flow.from} → ${flow.to}: ${flow.count} observed citation${flow.count === 1 ? "" : "s"}`}</title>
              </path>
            );
          })}
          {leftNames.map((name) => (
            <g key={`l-${name}`}>
              <circle
                cx="240"
                cy={yFor(name, leftNames)}
                r="4"
                className="chart-point"
              />
              <text
                x="228"
                y={yFor(name, leftNames) + 4}
                textAnchor="end"
                className="chart-node-label"
              >
                {shortNodeLabel(name)}
              </text>
            </g>
          ))}
          {rightNames.map((name) => (
            <g key={`r-${name}`}>
              <circle
                cx="640"
                cy={yFor(name, rightNames)}
                r="4"
                className="chart-point"
              />
              <text
                x="652"
                y={yFor(name, rightNames) + 4}
                className="chart-node-label"
              >
                {shortNodeLabel(name)}
              </text>
            </g>
          ))}
        </svg>
      </div>
      <ChartDataTable
        label="View venue citation flows as a table"
        headers={["Citing venue", "Cited venue", "Observed citations"]}
        rows={flows.map((flow) => [flow.from, flow.to, flow.count])}
      />
    </>
  );
}

function CommunityAnalysisView({
  works,
  selectedId,
  onSelect,
  scopeLabel,
}: {
  works: ChartWork[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  scopeLabel: string;
}) {
  const [minimumSize, setMinimumSize] = useState(1);
  const [dimension, setDimension] = useState<FlowDimension>("topic");
  const [minimumFlow, setMinimumFlow] = useState(1);
  const communities = useMemo(() => detectCitationCommunities(works), [works]);
  const flowData = useMemo(
    () => deriveCitationFlows(works, dimension),
    [works, dimension],
  );
  const shownCommunities = communities.filter(
    (community) => community.works.length >= minimumSize,
  );
  const shownFlows = flowData.flows
    .filter((flow) => flow.edges.length >= minimumFlow)
    .slice(0, 10);
  const scope = scopeLabel;
  const leftLabels = [...new Set(shownFlows.map((flow) => flow.from))];
  const rightLabels = [...new Set(shownFlows.map((flow) => flow.to))];
  const yFor = (name: string, values: string[]) =>
    32 + values.indexOf(name) * (236 / Math.max(values.length - 1, 1));
  const maxFlow = Math.max(1, ...shownFlows.map((flow) => flow.edges.length));

  return (
    <div className="community-analysis-view">
      <p className="community-scope">
        Scope: {scope}; {works.length} currently visible works and observed citation edges between them.
      </p>
      <section aria-labelledby="communities-heading">
        <div className="community-heading-row">
          <div>
            <h3 id="communities-heading">Citation communities</h3>
            <p>
              Deterministic weakly connected components: citation direction is ignored for grouping, edges are unweighted, and isolated works form one-work components.
            </p>
          </div>
          <label>
            Minimum works
            <select
              value={minimumSize}
              onChange={(event) => setMinimumSize(Number(event.target.value))}
            >
              {[1, 2, 5, 10].map((size) => (
                <option key={size} value={size}>{size}</option>
              ))}
            </select>
          </label>
        </div>
        {shownCommunities.length ? (
          <div className="chart-data-scroll" role="region" aria-label="Citation communities table" tabIndex={0}>
            <table className="community-table">
              <caption>
                Algorithmically inferred communities in {scope}; labels are specific to this graph scope.
              </caption>
              <thead>
                <tr>
                  <th scope="col">Community</th>
                  <th scope="col">Works</th>
                  <th scope="col">Internal directed citations</th>
                  <th scope="col">Works with assigned topics</th>
                  <th scope="col">Publications</th>
                </tr>
              </thead>
              <tbody>
                {shownCommunities.map((community, index) => (
                  <tr key={community.id}>
                    <th scope="row">Community {index + 1}</th>
                    <td>{community.works.length}</td>
                    <td>{community.internalEdges}</td>
                    <td>{community.topicCoverage} of {community.works.length}</td>
                    <td>
                      <details>
                        <summary>Show works</summary>
                        <ul className="community-evidence-list">
                          {community.works.slice(0, 100).map((work) => (
                            <li key={work.id}>
                              <button
                                type="button"
                                aria-pressed={work.id === selectedId}
                                onClick={() => onSelect(work.id)}
                              >
                                {work.title}{work.topics?.length ? ` · ${work.topics[0]}` : " · Topic unavailable"}{work.venue ? ` · ${work.venue}` : " · Venue unavailable"}
                              </button>
                            </li>
                          ))}
                        </ul>
                        {community.works.length > 100 ? (
                          <p>Showing 100 of {community.works.length} works.</p>
                        ) : null}
                      </details>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <ChartEmpty message="No communities match the selected minimum size in this graph scope." />
        )}
      </section>
      <section className="community-flow-section" aria-labelledby="citation-flows-heading">
        <div className="community-heading-row">
          <div>
            <h3 id="citation-flows-heading">Cross-disciplinary citation flows</h3>
            <p>
              Flows group observed citing-to-cited work edges by one reported classification per work.
            </p>
          </div>
          <div className="community-flow-filters">
            <label>
              Classification
              <select
                value={dimension}
                onChange={(event) => setDimension(event.target.value as FlowDimension)}
              >
                <option value="topic">First reported topic</option>
                <option value="venue">Publication venue</option>
              </select>
            </label>
            <label>
              Minimum citations
              <select
                value={minimumFlow}
                onChange={(event) => setMinimumFlow(Number(event.target.value))}
              >
                {[1, 2, 5].map((count) => (
                  <option key={count} value={count}>{count}</option>
                ))}
              </select>
            </label>
          </div>
        </div>
        <p className="community-coverage">
          Classification coverage: {flowData.classifiedEdges} of {flowData.observedEdges} observed citation edges have the selected field on both endpoints. Edges without classifications remain unassigned, not zero.
        </p>
        {shownFlows.length ? (
          <>
            <div className="chart-canvas">
              <svg viewBox="0 0 880 300" role="img" aria-labelledby="community-flow-title community-flow-desc">
                <title id="community-flow-title">Observed citation flows by {dimension === "topic" ? "reported topic" : "publication venue"}</title>
                <desc id="community-flow-desc">Directed lines run from the citing classification on the left to the cited classification on the right. Width reflects the number of observed citation edges.</desc>
                <text x="225" y="18" textAnchor="end" className="chart-axis-label">Citing</text>
                <text x="655" y="18" className="chart-axis-label">Cited</text>
                {shownFlows.map((flow) => (
                  <path
                    key={`${flow.from}:${flow.to}`}
                    d={`M 240 ${yFor(flow.from, leftLabels)} C 380 ${yFor(flow.from, leftLabels)}, 500 ${yFor(flow.to, rightLabels)}, 640 ${yFor(flow.to, rightLabels)}`}
                    className="chart-flow"
                    style={{ strokeWidth: 1.5 + (flow.edges.length / maxFlow) * 6 }}
                  >
                    <title>{`${flow.from} to ${flow.to}: ${flow.edges.length} observed citations`}</title>
                  </path>
                ))}
                {leftLabels.map((label) => (
                  <text key={`from:${label}`} x="228" y={yFor(label, leftLabels) + 4} textAnchor="end" className="chart-node-label">{shortNodeLabel(label)}</text>
                ))}
                {rightLabels.map((label) => (
                  <text key={`to:${label}`} x="652" y={yFor(label, rightLabels) + 4} className="chart-node-label">{shortNodeLabel(label)}</text>
                ))}
              </svg>
            </div>
            <div className="chart-data-scroll" role="region" aria-label="Citation flows and source edges table" tabIndex={0}>
              <table className="community-table">
                <caption>Top {shownFlows.length} citation flows in {scope}, with source edges for drill-down</caption>
                <thead>
                  <tr>
                    <th scope="col">Citing classification</th>
                    <th scope="col">Cited classification</th>
                    <th scope="col">Observed citations</th>
                    <th scope="col">Underlying publication edges</th>
                  </tr>
                </thead>
                <tbody>
                  {shownFlows.map((flow) => (
                    <tr key={`${flow.from}:${flow.to}`}>
                      <th scope="row">{flow.from}</th>
                      <td>{flow.to}</td>
                      <td>{flow.edges.length}</td>
                      <td>
                        <details>
                          <summary>Show {Math.min(flow.edges.length, 100)} of {flow.edges.length} edges</summary>
                          <ul className="community-evidence-list">
                            {flow.edges.slice(0, 100).map((edge) => (
                              <li key={`${edge.citingWorkId}:${edge.citedWorkId}`}>
                                <button type="button" onClick={() => onSelect(edge.citingWorkId)}>{edge.citingTitle}</button>
                                <span aria-hidden="true"> → </span>
                                <button type="button" onClick={() => onSelect(edge.citedWorkId)}>{edge.citedTitle}</button>
                              </li>
                            ))}
                          </ul>
                        </details>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <ChartEmpty message="No classified citation flows match this filter. Missing topic or venue data is not treated as a zero count." />
        )}
      </section>
    </div>
  );
}

function EvidenceGraph({
  works,
  selectedId,
  onSelect,
}: {
  works: ChartWork[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const ordered = [...works]
    .sort((a, b) =>
      a.id === selectedId
        ? -1
        : b.id === selectedId
          ? 1
          : a.id.localeCompare(b.id),
    )
    .slice(0, 20);
  if (!ordered.length)
    return (
      <ChartEmpty message="Search for publications to build a relationship graph from returned records." />
    );
  const ids = new Set(ordered.map((work) => work.id));
  const topicNames = [...new Set(ordered.flatMap((work) => work.topics ?? []))]
    .sort(
      (a, b) =>
        ordered.filter((work) => work.topics?.includes(b)).length -
        ordered.filter((work) => work.topics?.includes(a)).length,
    )
    .slice(0, 8);
  const venueNames = [
    ...new Set(ordered.flatMap((work) => (work.venue ? [work.venue] : []))),
  ]
    .sort(
      (a, b) =>
        ordered.filter((work) => work.venue === b).length -
        ordered.filter((work) => work.venue === a).length,
    )
    .slice(0, 8);
  const paperY = (id: string) =>
    28 +
    ordered.findIndex((work) => work.id === id) *
      (264 / Math.max(ordered.length - 1, 1));
  const topicY = (name: string) =>
    38 + topicNames.indexOf(name) * (236 / Math.max(topicNames.length - 1, 1));
  const venueY = (name: string) =>
    38 + venueNames.indexOf(name) * (236 / Math.max(venueNames.length - 1, 1));
  const citations = ordered.flatMap((work) =>
    work.referencedWorks
      .filter((id) => ids.has(id))
      .map((targetId) => ({ from: work.id, to: targetId })),
  );
  return (
    <>
      <div className="chart-canvas">
        <svg
          viewBox="0 0 1000 310"
          role="group"
          aria-labelledby="evidence-map-title"
          aria-describedby="evidence-map-desc"
        >
          <title id="evidence-map-title">
            Publication, topic, venue, and citation relationships
          </title>
          <desc id="evidence-map-desc">
            Solid arrows show observed citations. Separate dotted lines connect
            publications to their OpenAlex topics and venue metadata.
          </desc>
          <defs>
            <marker
              id="citation-arrow"
              markerWidth="7"
              markerHeight="7"
              refX="6"
              refY="3.5"
              orient="auto"
            >
              <path d="M0,0 L7,3.5 L0,7 Z" className="chart-arrowhead" />
            </marker>
          </defs>
          <text x="20" y="18" className="chart-axis-label">
            OpenAlex topics
          </text>
          <text x="500" y="18" textAnchor="middle" className="chart-axis-label">
            Publications
          </text>
          <text x="980" y="18" textAnchor="end" className="chart-axis-label">
            Venue labels
          </text>
          {ordered.flatMap((work) =>
            (work.topics ?? [])
              .filter((topic) => topicNames.includes(topic))
              .map((topic) => (
                <line
                  key={`${work.id}-topic-${topic}`}
                  x1="180"
                  y1={topicY(topic)}
                  x2="425"
                  y2={paperY(work.id)}
                  className="chart-topic-edge"
                />
              )),
          )}
          {ordered.flatMap((work) =>
            work.venue && venueNames.includes(work.venue)
              ? [
                  <line
                    key={`${work.id}-venue`}
                    x1="575"
                    y1={paperY(work.id)}
                    x2="820"
                    y2={venueY(work.venue)}
                    className="chart-venue-edge"
                  />,
                ]
              : [],
          )}
          {citations.map((edge, index) => (
            <line
              key={`${edge.from}-${edge.to}-${index}`}
              x1="500"
              y1={paperY(edge.from)}
              x2="500"
              y2={paperY(edge.to)}
              className="chart-citation-edge"
              markerEnd="url(#citation-arrow)"
            />
          ))}
          {topicNames.map((name) => (
            <g key={`topic-${name}`}>
              <circle
                cx="180"
                cy={topicY(name)}
                r="5"
                className="chart-topic-node"
              />
              <text
                x="166"
                y={topicY(name) + 4}
                textAnchor="end"
                className="chart-node-label"
              >
                {shortNodeLabel(name)}
              </text>
            </g>
          ))}
          {ordered.map((work) => (
            <g
              key={work.id}
              className="chart-mark"
              role="button"
              tabIndex={0}
              aria-label={`Select ${work.title}`}
              onClick={() => onSelect(work.id)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  if (event.key === " ") event.preventDefault();
                  onSelect(work.id);
                }
              }}
            >
              <title>{`${work.title} · ${work.year ?? "year unavailable"} · ${work.topics?.length ?? 0} assigned topics · ${work.venue ?? "venue unavailable"}`}</title>
              <circle
                cx="500"
                cy={paperY(work.id)}
                r={work.id === selectedId ? 7 : 4.5}
                className={
                  work.id === selectedId
                    ? "chart-point selected"
                    : "chart-point"
                }
              />
            </g>
          ))}
          {(() => {
            const activeWork = ordered.find((w) => w.id === selectedId);
            if (!activeWork) return null;
            return (
              <text
                x="512"
                y={paperY(activeWork.id) + 4}
                className="chart-point-label"
                pointerEvents="none"
              >
                {shortTitle(activeWork.title)}
              </text>
            );
          })()}
          {venueNames.map((name) => (
            <g key={`venue-${name}`}>
              <circle
                cx="820"
                cy={venueY(name)}
                r="5"
                className="chart-venue-node"
              />
              <text x="834" y={venueY(name) + 4} className="chart-node-label">
                {name.length > 28 ? `${name.slice(0, 25)}…` : name}
              </text>
            </g>
          ))}
        </svg>
        <div className="typed-legend">
          <span>
            <i className="citation-key" />
            Observed citation
          </span>
          <span>
            <i className="topic-key" />
            Assigned topic
          </span>
          <span>
            <i className="venue-key" />
            Venue metadata
          </span>
        </div>
      </div>
    </>
  );
}

type MetadataPath = {
  authorKey: string;
  authorName: string;
  topic: string;
  venue: string;
  count: number;
};

function AuthorTopicVenueFlow({ works }: { works: ChartWork[] }) {
  const counts = new Map<string, MetadataPath>();
  works.forEach((work) => {
    if (!work.venue || !work.topics?.length || !work.authors.length) return;
    const authors = work.authors.slice(0, 3).map((name, index) => {
      const entity = work.authorEntities?.[index];
      return { name, key: entity?.id ?? `${work.id}:author:${index}` };
    });
    work.topics.slice(0, 3).forEach((topic) =>
      authors.forEach((author) => {
        const key = JSON.stringify([author.key, topic, work.venue]);
        const path = counts.get(key) ?? {
          authorKey: author.key,
          authorName: author.name,
          topic,
          venue: work.venue!,
          count: 0,
        };
        path.count += 1;
        counts.set(key, path);
      }),
    );
  });
  const paths = [...counts.values()]
    .sort((a, b) => b.count - a.count)
    .slice(0, 9);
  if (!paths.length)
    return (
      <ChartEmpty message="This view needs returned works with author, OpenAlex topic, and venue metadata. It stays empty when those source fields are missing." />
    );
  const authors = [
    ...new Map<string, string>(
      paths.map((path) => [path.authorKey, path.authorName] as const),
    ).entries(),
  ];
  const topics = [...new Set(paths.map((path) => path.topic))];
  const venues = [...new Set(paths.map((path) => path.venue))];
  const yFor = (index: number, length: number) =>
    35 + index * (230 / Math.max(length - 1, 1));
  const authorIndex = new Map<string, number>(
    authors.map(([key], index) => [key, index] as const),
  );
  const topicIndex = new Map<string, number>(
    topics.map((name, index) => [name, index] as const),
  );
  const venueIndex = new Map<string, number>(
    venues.map((name, index) => [name, index] as const),
  );
  const linkCounts = new Map<
    string,
    { from: number; to: number; count: number; stage: "author" | "topic" }
  >();
  paths.forEach((path) => {
    const fromTopic = `a:${path.authorKey}:${path.topic}`;
    const toVenue = `t:${path.topic}:${path.venue}`;
    const a = linkCounts.get(fromTopic) ?? {
      from: authorIndex.get(path.authorKey)!,
      to: topicIndex.get(path.topic)!,
      count: 0,
      stage: "author" as const,
    };
    a.count += path.count;
    linkCounts.set(fromTopic, a);
    const t = linkCounts.get(toVenue) ?? {
      from: topicIndex.get(path.topic)!,
      to: venueIndex.get(path.venue)!,
      count: 0,
      stage: "topic" as const,
    };
    t.count += path.count;
    linkCounts.set(toVenue, t);
  });
  const maxCount = Math.max(
    ...[...linkCounts.values()].map((link) => link.count),
  );
  return (
    <>
      <div className="chart-canvas">
        <svg
          viewBox="0 0 1000 300"
          role="img"
          aria-labelledby="author-flow-title author-flow-desc"
        >
          <title id="author-flow-title">
            Author, topic, and venue co-occurrence flow
          </title>
          <desc id="author-flow-desc">
            Ribbons group metadata paths within returned publication records.
            They do not represent citations.
          </desc>
          <text x="20" y="18" className="chart-axis-label">
            Authors
          </text>
          <text x="500" y="18" textAnchor="middle" className="chart-axis-label">
            OpenAlex topics
          </text>
          <text x="980" y="18" textAnchor="end" className="chart-axis-label">
            Venues
          </text>
          {[...linkCounts.entries()].map(([key, link]) => {
            const y1 =
              link.stage === "author"
                ? yFor(link.from, authors.length)
                : yFor(link.from, topics.length);
            const y2 =
              link.stage === "author"
                ? yFor(link.to, topics.length)
                : yFor(link.to, venues.length);
            const x1 = link.stage === "author" ? 230 : 630;
            const x2 = link.stage === "author" ? 370 : 770;
            const width = 1 + (link.count / maxCount) * 6;
            return (
              <path
                key={key}
                d={`M ${x1} ${y1} C ${(x1 + x2) / 2} ${y1}, ${(x1 + x2) / 2} ${y2}, ${x2} ${y2}`}
                className="chart-flow"
                style={{ strokeWidth: width }}
              >
                <title>{`${link.count} returned work record${link.count === 1 ? "" : "s"} in this metadata path`}</title>
              </path>
            );
          })}
          {authors.map(([key, name], index) => (
            <g key={key}>
              <circle
                cx="230"
                cy={yFor(index, authors.length)}
                r="5"
                className="chart-point"
              />
              <text
                x="216"
                y={yFor(index, authors.length) + 4}
                textAnchor="end"
                className="chart-node-label"
              >
                {shortNodeLabel(name)}
              </text>
            </g>
          ))}
          {topics.map((name, index) => (
            <g key={name}>
              <circle
                cx="500"
                cy={yFor(index, topics.length)}
                r="5"
                className="chart-topic-node"
              />
              <text
                x="500"
                y={yFor(index, topics.length) - 9}
                textAnchor="middle"
                className="chart-node-label"
              >
                {shortNodeLabel(name)}
              </text>
            </g>
          ))}
          {venues.map((name, index) => (
            <g key={name}>
              <circle
                cx="770"
                cy={yFor(index, venues.length)}
                r="5"
                className="chart-venue-node"
              />
              <text
                x="784"
                y={yFor(index, venues.length) + 4}
                className="chart-node-label"
              >
                {shortNodeLabel(name)}
              </text>
            </g>
          ))}
        </svg>
      </div>
      <ChartDataTable
        label="View author, topic, and venue paths as a table"
        headers={["Author", "Assigned topic", "Venue", "Returned works"]}
        rows={paths.map((path) => [
          path.authorName,
          path.topic,
          path.venue,
          path.count,
        ])}
      />
    </>
  );
}

function documentVectors(works: ChartWork[]) {
  const stopWords = new Set(
    "a an and are as at be by for from in into is it of on or that the their this to was were with using based study paper research method results".split(
      " ",
    ),
  );
  const tokenized = works.map(
    (work) =>
      `${work.title} ${work.abstract ?? ""}`
        .slice(0, 6000)
        .toLowerCase()
        .match(/[\p{L}\p{N}]{3,}/gu)
        ?.filter((token) => !stopWords.has(token)) ?? [],
  );
  const documentFrequency = new Map<string, number>();
  tokenized.forEach((tokens) =>
    new Set(tokens).forEach((token) =>
      documentFrequency.set(token, (documentFrequency.get(token) ?? 0) + 1),
    ),
  );
  return tokenized.map((tokens) => {
    const counts = new Map<string, number>();
    tokens.forEach((token) => counts.set(token, (counts.get(token) ?? 0) + 1));
    const vector = new Map<string, number>();
    counts.forEach((count, token) => {
      const tf = 1 + Math.log(count);
      const idf =
        1 +
        Math.log(
          (works.length + 1) / ((documentFrequency.get(token) ?? 0) + 1),
        );
      vector.set(token, tf * idf);
    });
    const norm =
      Math.sqrt(
        [...vector.values()].reduce((sum, value) => sum + value * value, 0),
      ) || 1;
    vector.forEach((value, token) => vector.set(token, value / norm));
    return vector;
  });
}

function vectorDot(a: Map<string, number>, b: Map<string, number>) {
  const [small, large] = a.size <= b.size ? [a, b] : [b, a];
  let sum = 0;
  small.forEach((value, token) => {
    sum += value * (large.get(token) ?? 0);
  });
  return sum;
}

function principalAxis(matrix: number[][], prior?: number[]) {
  const n = matrix.length;
  let vector = Array.from(
    { length: n },
    (_, index) =>
      Math.sin((index + 1) * (prior ? 7.31 : 12.17)) +
      Math.cos((index + 3) * (prior ? 3.19 : 5.23)),
  );
  const normalize = (values: number[]) => {
    const norm = Math.sqrt(
      values.reduce((sum, value) => sum + value * value, 0),
    );
    return norm ? values.map((value) => value / norm) : values;
  };
  vector = normalize(vector);
  for (let step = 0; step < 120; step += 1) {
    const next = matrix.map((row) =>
      row.reduce((sum, value, index) => sum + value * vector[index], 0),
    );
    if (prior) {
      const projection = next.reduce(
        (sum, value, index) => sum + value * prior[index],
        0,
      );
      next.forEach((value, index) => {
        next[index] = value - projection * prior[index];
      });
    }
    const updated = normalize(next);
    const delta = updated.reduce(
      (sum, value, index) => sum + (value - vector[index]) ** 2,
      0,
    );
    vector = updated;
    if (delta < 1e-12) break;
  }
  const eigenvalue = Math.max(
    0,
    vector.reduce(
      (sum, value, index) =>
        sum +
        value *
          matrix[index].reduce(
            (rowSum, entry, col) => rowSum + entry * vector[col],
            0,
          ),
      0,
    ),
  );
  return { vector, eigenvalue };
}

function TextMap({
  works,
  selectedId,
  onSelect,
}: {
  works: ChartWork[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const [threshold, setThreshold] = useState(0.2);
  const mappedWorks = [...works]
    .sort((a, b) => (a.id === selectedId ? -1 : b.id === selectedId ? 1 : 0))
    .slice(0, 50);
  if (mappedWorks.length < 3)
    return (
      <ChartEmpty message="At least three returned works are needed for a local text profile map." />
    );
  const vectors = documentVectors(mappedWorks);
  const n = vectors.length;
  const similarities = vectors.map((vector, i) =>
    vectors.map((other, j) => (i === j ? 1 : vectorDot(vector, other))),
  );
  const gram = similarities.map((row) => row.map((value) => 2 * value));
  const rowMeans = gram.map(
    (row) => row.reduce((sum, value) => sum + value, 0) / n,
  );
  const grandMean = rowMeans.reduce((sum, value) => sum + value, 0) / n;
  const centered = gram.map((row, i) =>
    row.map((value, j) => value - rowMeans[i] - rowMeans[j] + grandMean),
  );
  const first = principalAxis(centered);
  const residual = centered.map((row, i) =>
    row.map(
      (value, j) =>
        value - first.eigenvalue * first.vector[i] * first.vector[j],
    ),
  );
  const second = principalAxis(residual, first.vector);
  const rawX = first.vector.map((value) => value * Math.sqrt(first.eigenvalue));
  const rawY = second.vector.map(
    (value) => value * Math.sqrt(second.eigenvalue),
  );
  const scale = (values: number[]) => {
    const low = Math.min(...values);
    const high = Math.max(...values);
    return values.map((value) =>
      high - low < 1e-8 ? 0.5 : 0.09 + ((value - low) / (high - low)) * 0.82,
    );
  };
  const x = scale(rawX);
  const y = scale(rawY);
  const positions = mappedWorks.map((_, index) => ({
    x: 45 + x[index] * 790,
    y: 22 + (1 - y[index]) * 250,
  }));
  const edgeKeys = new Set<string>();
  similarities.forEach((row, index) =>
    row
      .map((value, other) => ({ value, other }))
      .filter((item) => item.other !== index)
      .sort((a, b) => b.value - a.value)
      .slice(0, 2)
      .forEach((item) => {
        if (item.value >= threshold)
          edgeKeys.add(
            `${Math.min(index, item.other)}:${Math.max(index, item.other)}`,
          );
      }),
  );
  const edges = [...edgeKeys].map((key) => key.split(":").map(Number));
  const selectedIndex = mappedWorks.findIndex((work) => work.id === selectedId);
  const topicCounts = new Map<string, number>();
  mappedWorks.forEach((work) =>
    (work.topics ?? [])
      .slice(0, 1)
      .forEach((topic) =>
        topicCounts.set(topic, (topicCounts.get(topic) ?? 0) + 1),
      ),
  );
  const topicCategories = [...topicCounts.keys()]
    .sort((a, b) => topicCounts.get(b)! - topicCounts.get(a)!)
    .slice(0, 5);
  const topicColor = (work: ChartWork) => {
    const topic = work.topics?.[0];
    if (!topic) return "chart-point";
    const category = topicCategories.indexOf(topic);
    return category < 0 ? "chart-point" : `chart-point topic-${category}`;
  };
  return (
    <>
      <div className="chart-canvas text-map-canvas">
        <div className="text-map-controls">
          <label htmlFor="text-threshold">
            Minimum term similarity <strong>{threshold.toFixed(2)}</strong>
          </label>
          <input
            id="text-threshold"
            className="year-filter"
            type="range"
            min="0.05"
            max="0.8"
            step="0.05"
            value={threshold}
            onChange={(event) => setThreshold(Number(event.target.value))}
          />
        </div>
        <svg
          viewBox="0 0 880 300"
          role="group"
          aria-labelledby="text-map-title"
          aria-describedby="text-map-desc"
        >
          <title id="text-map-title">Local TF-IDF text profile map</title>
          <desc id="text-map-desc">
            A two-dimensional projection of term-weighted title and abstract
            vectors for up to 50 returned works. Dashed lines show cosine term
            similarity, not citation.
          </desc>
          {edges.map(([a, b]) => (
            <line
              key={`${a}-${b}`}
              x1={positions[a].x}
              y1={positions[a].y}
              x2={positions[b].x}
              y2={positions[b].y}
              className="chart-text-edge"
            />
          ))}
          {mappedWorks.map((work, index) => (
            <g
              key={work.id}
              className="chart-mark"
              role="button"
              tabIndex={0}
              aria-label={`Select ${work.title}; term similarity ${selectedIndex >= 0 ? similarities[selectedIndex][index].toFixed(2) : "not compared to a selected work"}`}
              onClick={() => onSelect(work.id)}
              onKeyDown={(event) => {
                if (event.key === "Enter" || event.key === " ") {
                  if (event.key === " ") event.preventDefault();
                  onSelect(work.id);
                }
              }}
            >
              <title>{`${work.title} · cosine term similarity ${selectedIndex >= 0 ? similarities[selectedIndex][index].toFixed(3) : "not available"} to selected paper`}</title>
              <circle
                cx={positions[index].x}
                cy={positions[index].y}
                r={work.id === selectedId ? 8 : 5}
                className={
                  work.id === selectedId
                    ? "chart-point selected"
                    : topicColor(work)
                }
              />
            </g>
          ))}
          {(() => {
            if (selectedIndex < 0) return null;
            return (
              <text
                x={positions[selectedIndex].x + 10}
                y={positions[selectedIndex].y - 10}
                className="chart-point-label"
                pointerEvents="none"
              >
                {shortTitle(mappedWorks[selectedIndex].title)}
              </text>
            );
          })()}
          <text
            x="440"
            y="296"
            textAnchor="middle"
            className="chart-axis-label"
          >
            Text profile dimension 1
          </text>
          <text
            x="12"
            y="150"
            textAnchor="middle"
            transform="rotate(-90 12 150)"
            className="chart-axis-label"
          >
            Text profile dimension 2
          </text>
        </svg>
        <div className="text-map-legend" aria-label="Topic colors">
          {topicCategories.map((topic, index) => (
            <span key={topic}>
              <i className={`topic-swatch topic-${index}`} />
              {topic.length > 30 ? `${topic.slice(0, 27)}…` : topic}
            </span>
          ))}
        </div>
        <div className="text-map-note">
          Node color shows the first OpenAlex topic when available. Layout uses
          title and abstract terms; links show cosine overlap.
        </div>
      </div>
      <>
        <ChartDataTable
          label="View text-map similarities as a table"
          headers={[
            "Publication",
            "Cosine term similarity to selected",
            "First assigned topic",
          ]}
          rows={mappedWorks.map((work, index) => [
            work.title,
            selectedIndex >= 0
              ? similarities[selectedIndex][index].toFixed(3)
              : "Not compared",
            work.topics?.[0] ?? "Unavailable",
          ])}
        />
      </>
    </>
  );
}

function CitationDistribution({ works }: { works: ChartWork[] }) {
  const values = works.flatMap((work) =>
    work.providerCitedByCount === null ? [] : [work.providerCitedByCount],
  );
  if (values.length < 2)
    return (
      <ChartEmpty message="Citation counts are unavailable for enough returned works to form a distribution." />
    );
  const max = Math.max(...values);
  const bucketCount = Math.min(4, max + 1);
  const buckets = Array.from({ length: bucketCount }, (_, index) => ({
    low: Math.floor((index * (max + 1)) / bucketCount),
    high: Math.floor(((index + 1) * (max + 1)) / bucketCount) - 1,
    count: 0,
  }));
  values.forEach((value) => {
    const index = Math.min(
      buckets.length - 1,
      Math.floor((value / (max + 1)) * bucketCount),
    );
    if (index >= 0) buckets[index].count += 1;
  });
  const peak = Math.max(...buckets.map((bucket) => bucket.count), 1);
  return (
    <>
      <div className="chart-canvas">
        <svg
          viewBox="0 0 880 300"
          role="img"
          aria-labelledby="distribution-title distribution-desc"
        >
          <title id="distribution-title">
            Provider-reported citation count distribution
          </title>
          <desc id="distribution-desc">
            Bars show the number of returned works in each equal-width range of
            OpenAlex citation totals. These counts do not measure quality.
          </desc>
          {[0, 1, 2, 3, 4].map((step) => {
            const y = 250 - (step / 4) * 210;
            return (
              <g key={step}>
                <line
                  x1="70"
                  y1={y}
                  x2="835"
                  y2={y}
                  className="chart-gridline"
                />
                <text
                  x="58"
                  y={y + 4}
                  textAnchor="end"
                  className="chart-axis-label"
                >
                  {Math.round((peak * step) / 4)}
                </text>
              </g>
            );
          })}
          {buckets.map((bucket, index) => {
            const slot = 750 / buckets.length;
            const x = 80 + index * slot + 22;
            const height = (bucket.count / peak) * 210;
            return (
              <g key={index}>
                <rect
                  x={x}
                  y={250 - height}
                  width={slot - 44}
                  height={height}
                  rx="3"
                  className="chart-bar"
                >
                  <title>{`${bucket.count} works · ${bucket.low}–${bucket.high} provider-reported citations`}</title>
                </rect>
                <text
                  x={x + (slot - 44) / 2}
                  y="273"
                  textAnchor="middle"
                  className="chart-axis-label"
                >
                  {bucket.low}–{bucket.high}
                </text>
              </g>
            );
          })}
          <text
            x="450"
            y="296"
            textAnchor="middle"
            className="chart-axis-label"
          >
            Provider-reported citation count · OpenAlex
          </text>
        </svg>
      </div>
      <ChartDataTable
        label="View citation distribution as a table"
        headers={["Provider citation count range", "Returned works"]}
        rows={buckets.map((bucket) => [
          `${bucket.low}–${bucket.high}`,
          bucket.count,
        ])}
      />
    </>
  );
}

function ChartEmpty({ message }: { message: string }) {
  return (
    <div className="chart-empty" role="status">
      {message}
    </div>
  );
}

function RelationshipMetricsTable({
  kind,
  relationships,
  workTitles,
}: {
  kind: "co-citation" | "bibliographic-coupling";
  relationships: ReturnType<typeof deriveCitationRelationshipMetrics>["coCitation"];
  workTitles: Map<string, string>;
}) {
  const coCitation = kind === "co-citation";
  const relationLabel = coCitation ? "Co-citation" : "Bibliographic coupling";
  const evidenceLabel = coCitation ? "Shared citing works" : "Shared references";
  return (
    <div
      className="chart-data-scroll"
      role="region"
      aria-label={`${relationLabel} metrics table`}
      tabIndex={0}
    >
      <table className={`relationship-table ${kind}`}>
        <caption>{relationLabel} metrics in the returned work scope</caption>
        <thead>
          <tr>
            <th scope="col">Work pair</th>
            <th scope="col">Shared count</th>
            <th scope="col">Jaccard strength</th>
            <th scope="col">Cosine strength</th>
            <th scope="col">{evidenceLabel}</th>
          </tr>
        </thead>
        <tbody>
          {relationships.map((relationship) => (
            <tr key={`${relationship.firstWorkId}:${relationship.secondWorkId}`}>
              <th scope="row">
                <span className="relationship-pair">
                  <span className="relationship-badge" aria-hidden="true">
                    {coCitation ? "●" : "◆"}
                  </span>
                  <span className="visually-hidden">{relationLabel}: </span>
                  {relationship.firstWorkTitle} ↔ {relationship.secondWorkTitle}
                </span>
              </th>
              <td>{relationship.sharedCount}</td>
              <td>{relationship.jaccard.toFixed(3)}</td>
              <td>{relationship.cosine.toFixed(3)}</td>
              <td>
                {relationship.sharedEvidence
                  .map((id) => workTitles.get(id) ?? id)
                  .join(", ")}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function CitationPathView({
  works,
  selectedId,
}: {
  works: ChartWork[];
  selectedId: string | null;
}) {
  const initialStart = selectedId && works.some((work) => work.id === selectedId)
    ? selectedId
    : (works[0]?.id ?? "");
  const [startId, setStartId] = useState(initialStart);
  const [targetId, setTargetId] = useState(
    works.find((work) => work.id !== initialStart)?.id ?? "",
  );
  const [maxDepth, setMaxDepth] = useState(DEFAULT_CITATION_PATH_LIMITS.maxDepth);
  const [maxNodes, setMaxNodes] = useState(DEFAULT_CITATION_PATH_LIMITS.maxNodes);
  const [maxEdges, setMaxEdges] = useState(DEFAULT_CITATION_PATH_LIMITS.maxEdges);
  const [maxTimeMs, setMaxTimeMs] = useState(DEFAULT_CITATION_PATH_LIMITS.maxTimeMs);
  const [result, setResult] = useState<ReturnType<typeof findShortestCitationPath> | null>(null);
  const workById = new Map(works.map((work) => [work.id, work]));
  const idsInOrder = result?.status === "found" ? [...result.workIds].reverse() : [];

  return (
    <section className="citation-path-view" aria-labelledby="citation-path-heading">
      <h3 id="citation-path-heading">Shortest observed citation path</h3>
      <p className="citation-path-scope">
        Search is limited to {works.length} works currently loaded in this graph and their observed reference edges.
        It does not search or rule out paths in the full indexed corpus.
      </p>
      {works.length < 2 ? (
        <ChartEmpty message="Load at least two works into the graph before searching for a path." />
      ) : null}
      <div className="citation-path-controls">
        <label>
          Starting publication
          <select value={startId} onChange={(event) => { setStartId(event.target.value); setResult(null); }}>
            {works.map((work) => <option key={work.id} value={work.id}>{work.title}</option>)}
          </select>
        </label>
        <label>
          Destination publication
          <select value={targetId} onChange={(event) => { setTargetId(event.target.value); setResult(null); }}>
            {works.map((work) => <option key={work.id} value={work.id}>{work.title}</option>)}
          </select>
        </label>
        <label>
          Maximum path length
          <select value={maxDepth} onChange={(event) => { setMaxDepth(Number(event.target.value)); setResult(null); }}>
            {[2, 4, 6, 8].map((value) => <option key={value} value={value}>{value} edges</option>)}
          </select>
        </label>
        <label>
          Maximum nodes
          <select value={maxNodes} onChange={(event) => { setMaxNodes(Number(event.target.value)); setResult(null); }}>
            {[50, 100, 200].map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        <label>
          Maximum edges
          <select value={maxEdges} onChange={(event) => { setMaxEdges(Number(event.target.value)); setResult(null); }}>
            {[250, 500, 1000].map((value) => <option key={value} value={value}>{value}</option>)}
          </select>
        </label>
        <label>
          Maximum search time
          <select value={maxTimeMs} onChange={(event) => { setMaxTimeMs(Number(event.target.value)); setResult(null); }}>
            {[50, 100, 250].map((value) => <option key={value} value={value}>{value} ms</option>)}
          </select>
        </label>
        <button
          type="button"
          className="citation-path-submit"
          disabled={!startId || !targetId || startId === targetId}
          onClick={() => setResult(findShortestCitationPath(works, startId, targetId, { maxDepth, maxNodes, maxEdges, maxTimeMs }))}
        >
          Find shortest path
        </button>
      </div>
      <p className="citation-path-method">
        Edges follow observed citation direction from citing work to cited work. The lineage list reverses the path to show cited works first; reported years are shown as supplied and may contain chronology anomalies.
      </p>
      {result?.status === "found" ? (
        <div className="citation-path-result" role="status">
          <p>{result.workIds.length - 1} observed edges · {result.exploredNodes} nodes and {result.exploredEdges} edges examined</p>
          <ol aria-label="Citation lineage, cited work first">
            {idsInOrder.map((id, index) => {
              const work = workById.get(id);
              if (!work) return null;
              return (
                <li key={id}>
                  <span className="citation-path-year">{work.year ?? "Year unknown"}</span>
                  <span>{work.title}</span>
                  {index < idsInOrder.length - 1 ? <small>Cited by the next work</small> : null}
                </li>
              );
            })}
          </ol>
        </div>
      ) : null}
      {result?.status === "not-found-limited" ? (
        <ChartEmpty message={`No path was found within these limits (${result.limits.maxDepth} edges deep, ${result.limits.maxNodes} nodes, ${result.limits.maxEdges} edges, ${result.limits.maxTimeMs} ms). Search stopped before exhausting the loaded graph; this says nothing about paths in the indexed corpus.`} />
      ) : null}
      {result?.status === "not-found-complete" ? (
        <ChartEmpty message={`No path connects these works in the loaded graph after examining ${result.exploredNodes} nodes and ${result.exploredEdges} edges. The search was complete for this loaded scope only; the indexed corpus may contain other paths.`} />
      ) : null}
    </section>
  );
}

function SharedRelationships({
  coCitation,
  bibliographicCoupling,
  works,
}: {
  coCitation: ReturnType<typeof deriveCitationRelationshipMetrics>["coCitation"];
  bibliographicCoupling: ReturnType<typeof deriveCitationRelationshipMetrics>["bibliographicCoupling"];
  works: ChartWork[];
}) {
  const workTitles = new Map(works.map((work) => [work.id, work.title]));
  return (
    <div className="relationship-view">
      <div className="relationship-legend" aria-label="Relationship type legend">
        <span>
          <i className="relationship-badge co-citation" aria-hidden="true">
            ●
          </i>
          Co-citation: returned works cited by the same returned publication
        </span>
        <span>
          <i className="relationship-badge bibliographic-coupling" aria-hidden="true">
            ◆
          </i>
          Bibliographic coupling: returned works with shared reported references
        </span>
      </div>
      <p className="relationship-method">
        Jaccard strength is the shared count divided by the union of each
        relationship set. Cosine strength is the shared count divided by the
        square root of the product of set sizes. Both range from 0 to 1.
      </p>
      <section className="relationship-section" aria-labelledby="co-citation-heading">
        <h3 id="co-citation-heading">Observed co-citation</h3>
        {coCitation.length ? (
          <RelationshipMetricsTable
            kind="co-citation"
            relationships={coCitation}
            workTitles={workTitles}
          />
        ) : (
          <ChartEmpty message="No pair of returned works shares a returned citing work in this scope." />
        )}
      </section>
      <section
        className="relationship-section"
        aria-labelledby="bibliographic-coupling-heading"
      >
        <h3 id="bibliographic-coupling-heading">Bibliographic coupling</h3>
        {bibliographicCoupling.length ? (
          <RelationshipMetricsTable
            kind="bibliographic-coupling"
            relationships={bibliographicCoupling}
            workTitles={workTitles}
          />
        ) : (
          <ChartEmpty message="No pair of returned works shares a reported reference in this scope." />
        )}
      </section>
    </div>
  );
}

function PublicationComparisonView({
  comparisonWorks,
  graphWorks,
  comparisonIds,
  onComparisonIdsChange,
  selectedId,
  onSelect,
  query,
  source,
  retrievedAt,
  datasetReleaseId,
  scopeLabel,
  filters,
}: {
  comparisonWorks: ComparisonWork[];
  graphWorks: ComparisonWork[];
  comparisonIds: string[];
  onComparisonIdsChange: (ids: string[]) => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
  query: string;
  source: string;
  retrievedAt: string | null;
  datasetReleaseId: string | null;
  scopeLabel: string;
  filters: string;
}) {
  const [view, setView] = useState<"metadata" | "timeline" | "graph" | "relationships">("metadata");
  const [message, setMessage] = useState("");
  const selectedWorks = comparisonIds
    .map((id) => comparisonWorks.find((work) => work.id === id))
    .filter((work): work is ComparisonWork => Boolean(work));
  const availableIds = new Set(comparisonWorks.map((work) => work.id));
  const missingIds = comparisonIds.filter((id) => !availableIds.has(id));
  const comparison = useMemo(
    () => derivePublicationComparison(selectedWorks, graphWorks),
    [selectedWorks, graphWorks],
  );
  const workById = new Map([...graphWorks, ...comparisonWorks].map((work) => [work.id, work]));

  const toggleWork = (workId: string, checked: boolean) => {
    if (checked) {
      if (!comparisonIds.includes(workId) && comparisonIds.length < 4) {
        onComparisonIdsChange([...comparisonIds, workId]);
      }
    } else {
      onComparisonIdsChange(comparisonIds.filter((id) => id !== workId));
    }
    setMessage("");
  };

  const comparisonUrl = () => {
    const params = new URLSearchParams();
    params.set("q", query);
    selectedWorks.forEach((work) => params.append("compare", work.id));
    return `${window.location.origin}/?${params.toString()}`;
  };

  const copyComparisonLink = async () => {
    const url = comparisonUrl();
    try {
      await navigator.clipboard.writeText(url);
      setMessage("Comparison link copied.");
    } catch {
      setMessage(`Clipboard unavailable. Copy this link: ${url}`);
    }
  };

  const exportComparison = () => {
    const exportData = {
      schemaVersion: 1,
      provenance: {
        generatedAt: new Date().toISOString(),
        query,
        source,
        retrievedAt,
        datasetReleaseId,
        graphScope: scopeLabel,
        filters,
        licensing: "Metadata and identifiers only; consult the listed source for applicable licensing terms.",
      },
      definitions: {
        providerCitedByCount: "Provider-reported total; may include works outside the loaded graph.",
        observedCitationEdges: "Explicit reference IDs reported by either selected work that point to the other selected work.",
        sharedReferences: "Intersection of the selected works' reported referenced-work IDs; targets may be outside the loaded graph.",
        sharedCiters: "Third-party works in the loaded graph that report references to both selected works.",
        neighborhoods: "Incoming and outgoing citation edges whose endpoints are both in the current graph scope.",
        semanticSimilarity: "Unavailable because this workspace contains no semantic embeddings.",
      },
      works: selectedWorks.map((work) => ({
        id: work.id,
        sourceId: work.sourceId ?? null,
        title: work.title,
        doi: work.doi,
        year: work.year,
        type: work.type,
        authors: work.authors,
        topics: work.topics ?? null,
        venue: work.venue,
        providerCitedByCount: work.providerCitedByCount,
        openAccess: work.openAccess,
        retracted: work.retracted,
        referencedWorks: work.referencedWorks,
      })),
      pairComparisons: comparison.pairs,
      citationNeighborhoods: comparison.neighborhoods,
    };
    const file = new Blob([JSON.stringify(exportData, null, 2)], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = url;
    link.download = "evidencegraph-publication-comparison.json";
    link.click();
    URL.revokeObjectURL(url);
  };

  return (
    <section className="publication-comparison" aria-labelledby="comparison-heading">
      <div className="comparison-header">
        <div>
          <h3 id="comparison-heading">Publication comparison</h3>
          <p>
            Select two to four returned works. Scope: {scopeLabel}. Provider citation totals and observed graph edges are reported separately.
          </p>
        </div>
        <div className="comparison-actions">
          <button type="button" disabled={selectedWorks.length < 2} onClick={() => void copyComparisonLink()}>
            Share comparison
          </button>
          <button type="button" disabled={selectedWorks.length < 2} onClick={exportComparison}>
            Export JSON
          </button>
        </div>
      </div>
      <fieldset className="comparison-selection">
        <legend>Select up to four publications from this result set ({comparisonIds.length}/4 selected)</legend>
        {comparisonWorks.length ? (
          <div className="comparison-work-options">
            {comparisonWorks.map((work) => {
              const checked = comparisonIds.includes(work.id);
              return (
                <label key={work.id}>
                  <input
                    type="checkbox"
                    checked={checked}
                    disabled={!checked && comparisonIds.length >= 4}
                    onChange={(event) => toggleWork(work.id, event.target.checked)}
                  />
                  <span>{work.title}<small>{work.year ?? "Year unavailable"} · {work.authors[0] ?? "Authors unavailable"}</small></span>
                </label>
              );
            })}
          </div>
        ) : (
          <ChartEmpty message="Search for publications before starting a comparison." />
        )}
      </fieldset>
      {missingIds.length ? (
        <div className="comparison-missing" role="status">
          <p>{missingIds.length} comparison item(s) from the shared link are not in this search result set. They are not substituted with different records.</p>
          {missingIds.map((id) => <button key={id} type="button" onClick={() => onComparisonIdsChange(comparisonIds.filter((item) => item !== id))}>Remove unavailable item {id}</button>)}
        </div>
      ) : null}
      {selectedWorks.length < 2 ? (
        <ChartEmpty message="Select at least two publications to compare their metadata and citation evidence." />
      ) : (
        <>
          <div className="comparison-view-tabs" role="group" aria-label="Comparison views">
            {([
              ["metadata", "Metadata"],
              ["relationships", "Relationships"],
              ["timeline", "Timeline"],
              ["graph", "Citation graph"],
            ] as const).map(([id, label]) => (
              <button key={id} type="button" aria-pressed={view === id} onClick={() => setView(id)}>{label}</button>
            ))}
          </div>
          {view === "metadata" ? (
            <>
              <p className="comparison-definition">Fields come from the listed source records. A provider-reported citation total may include works outside this graph; it is not a count of the visible observed edges. Missing source fields are shown as unavailable.</p>
              <div className="chart-data-scroll" role="region" aria-label="Publication metadata comparison" tabIndex={0}>
                <table className="comparison-table">
                  <caption>Metadata comparison. Missing provider fields are labeled unavailable.</caption>
                  <thead><tr><th scope="col">Field</th>{selectedWorks.map((work) => <th scope="col" key={work.id}>{work.title}</th>)}</tr></thead>
                  <tbody>
                    {([
                      ["Publication year", (work: ComparisonWork) => work.year ?? "Unavailable"],
                      ["Document type", (work: ComparisonWork) => work.type?.replaceAll("_", " ") ?? "Unavailable"],
                      ["Authors", (work: ComparisonWork) => work.authors.length ? work.authors.join("; ") : "Unavailable"],
                      ["Venue", (work: ComparisonWork) => work.venue ?? "Unavailable"],
                      ["Reported topics", (work: ComparisonWork) => work.topics?.length ? work.topics.join("; ") : "Unavailable"],
                      ["DOI", (work: ComparisonWork) => work.doi ?? "Unavailable"],
                      ["Provider-reported citations", (work: ComparisonWork) => work.providerCitedByCount?.toLocaleString() ?? "Unavailable"],
                      ["Open access", (work: ComparisonWork) => work.openAccess === null ? "Unavailable" : work.openAccess ? "Yes" : "No"],
                      ["Retraction status", (work: ComparisonWork) => work.retracted === null ? "Unavailable" : work.retracted ? "Retracted" : "Not reported as retracted"],
                      ["Source work ID", (work: ComparisonWork) => work.sourceId ?? "Unavailable"],
                    ] as Array<[string, (work: ComparisonWork) => string]>).map(([field, value]) => (
                      <tr key={field}><th scope="row">{field}</th>{selectedWorks.map((work) => <td key={work.id}>{value(work)}</td>)}</tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : null}
          {view === "relationships" ? (
            <div className="comparison-relationships">
              <p className="comparison-definition">
                Direct citation shows whether one selected work reports the other as a reference in the returned source records. No direct edge reported does not prove absence outside those records. Shared references use the intersection of reported reference IDs. Shared citers count only third-party works in the currently loaded graph. Semantic similarity is unavailable because no embeddings are present.
              </p>
              <div className="chart-data-scroll" role="region" aria-label="Pairwise citation evidence comparison" tabIndex={0}>
                <table className="comparison-table">
                  <caption>Pairwise citation relationships and source evidence</caption>
                  <thead><tr><th scope="col">Selected pair</th><th scope="col">Observed direct citation</th><th scope="col">Shared references</th><th scope="col">Shared citing works in graph</th><th scope="col">Semantic similarity</th></tr></thead>
                  <tbody>
                    {comparison.pairs.map((pair) => {
                      const first = workById.get(pair.firstWorkId);
                      const second = workById.get(pair.secondWorkId);
                      const direct = pair.directCitation === "both"
                        ? "Both directions reported"
                        : pair.directCitation === "first-cites-second"
                          ? "First cites second"
                          : pair.directCitation === "second-cites-first"
                            ? "Second cites first"
                            : "No direct edge reported between this pair";
                      return (
                        <tr key={`${pair.firstWorkId}:${pair.secondWorkId}`}>
                          <th scope="row">{first?.title ?? pair.firstWorkId} ↔ {second?.title ?? pair.secondWorkId}</th>
                          <td>{direct}</td>
                          <td><details><summary>{pair.sharedReferenceIds.length} shared IDs</summary><ul>{pair.sharedReferenceIds.slice(0, 100).map((id) => <li key={id}>{workById.get(id)?.title ?? id}</li>)}</ul>{pair.sharedReferenceIds.length > 100 ? <p>Showing 100 of {pair.sharedReferenceIds.length} IDs.</p> : null}</details></td>
                          <td><details><summary>{pair.sharedCiterWorks.length} loaded works</summary><ul>{pair.sharedCiterWorks.map((work) => <li key={work.id}><button type="button" onClick={() => onSelect(work.id)}>{work.title}</button></li>)}</ul></details></td>
                          <td>Unavailable (no embeddings)</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <div className="comparison-neighborhoods">
                <h4>Loaded citation neighborhoods</h4>
                <p>Incoming and outgoing edges are counted only when the other endpoint is present in the current graph scope.</p>
                {comparison.neighborhoods.map((neighborhood) => {
                  const work = workById.get(neighborhood.workId);
                  return (
                    <details key={neighborhood.workId}>
                      <summary>{work?.title ?? neighborhood.workId}: {neighborhood.outgoingLoaded.length} outgoing, {neighborhood.incomingLoaded.length} incoming loaded edges</summary>
                      <ul className="comparison-neighbor-list">
                        {neighborhood.outgoingLoaded.map((item) => <li key={`out:${item.id}`}>References <button type="button" onClick={() => onSelect(item.id)}>{item.title}</button></li>)}
                        {neighborhood.incomingLoaded.map((item) => <li key={`in:${item.id}`}>Cited by <button type="button" onClick={() => onSelect(item.id)}>{item.title}</button></li>)}
                        <li>{neighborhood.referenceIdsOutsideLoadedGraph.length} reported reference IDs outside the loaded graph</li>
                      </ul>
                    </details>
                  );
                })}
              </div>
            </div>
          ) : null}
          {view === "timeline" ? (
            <>
              <p className="comparison-definition">Publication years are provider-supplied; lines are observed citation edges among selected works only.</p>
              <Timeline works={selectedWorks} selectedId={selectedWorks.some((work) => work.id === selectedId) ? selectedId : selectedWorks[0].id} onSelect={onSelect} />
            </>
          ) : null}
          {view === "graph" ? (
            <>
              <p className="comparison-definition">Solid citation arrows are observed references among these selected works. Metadata connectors are source-reported authors, topics, and venues.</p>
              <EvidenceGraph works={selectedWorks} selectedId={selectedWorks.some((work) => work.id === selectedId) ? selectedId : selectedWorks[0].id} onSelect={onSelect} />
            </>
          ) : null}
        </>
      )}
      {message ? <p className="comparison-message" role="status">{message}</p> : null}
    </section>
  );
}

function GraphAnalyticsView({
  works,
  datasetReleaseId,
  scopeLabel,
}: {
  works: ChartWork[];
  datasetReleaseId: string | null;
  scopeLabel: string;
}) {
  const activeRequestId = useRef(0);
  const [calculation, setCalculation] = useState<
    | { scopeKey: string; status: "ready"; metrics: GraphAnalytics; calculatedAt: string }
    | { scopeKey: string; status: "error"; error: string }
    | null
  >(null);
  const scopeKey = JSON.stringify([
    datasetReleaseId,
    works.map(({ id, title, year, referencedWorks }) => [id, title, year, referencedWorks]),
  ]);
  useEffect(() => {
    if (!datasetReleaseId || works.length > 250) return;
    const requestId = ++activeRequestId.current;

    let worker: Worker;
    try {
      worker = new Worker(new URL("./graph-analytics.worker.ts", import.meta.url), {
        type: "module",
      });
    } catch {
      const errorTimer = window.setTimeout(() => {
        if (activeRequestId.current !== requestId) return;
        setCalculation({
          scopeKey,
          status: "error",
          error: "Graph metrics are unavailable because the calculation worker could not start.",
        });
      }, 0);
      return () => {
        activeRequestId.current += 1;
        window.clearTimeout(errorTimer);
      };
    }

    worker.addEventListener("message", (event: MessageEvent<{
      requestId: number;
      metrics?: GraphAnalytics;
      error?: string;
    }>) => {
      if (
        event.data.requestId !== requestId ||
        activeRequestId.current !== requestId
      ) return;
      if (event.data.error || !event.data.metrics) {
        setCalculation({
          scopeKey,
          status: "error",
          error: event.data.error ?? "Graph metrics could not be calculated for this scope.",
        });
        return;
      }
      setCalculation({
        scopeKey,
        status: "ready",
        metrics: event.data.metrics,
        calculatedAt: new Date().toISOString(),
      });
    });
    worker.addEventListener("error", () => {
      if (activeRequestId.current !== requestId) return;
      setCalculation({
        scopeKey,
        status: "error",
        error: "Graph metrics are unavailable because the calculation worker failed.",
      });
    });
    worker.postMessage({ requestId, works });
    return () => {
      activeRequestId.current += 1;
      worker.terminate();
    };
  }, [datasetReleaseId, scopeKey, works]);
  const currentCalculation = calculation?.scopeKey === scopeKey ? calculation : null;
  if (!datasetReleaseId) {
    return <ChartEmpty message="Graph metrics require an indexed dataset release. Search results without a release ID are not treated as indexed corpus metrics." />;
  }
  if (works.length > 250) {
    return <ChartEmpty message={`This exact metrics view is bounded to 250 works; the current scope contains ${works.length}. Narrow the indexed graph before calculating.`} />;
  }
  if (currentCalculation?.status === "error") {
    return <ChartEmpty message={currentCalculation.error} />;
  }
  if (currentCalculation?.status !== "ready") {
    return <ChartEmpty message="Calculating graph metrics in a worker…" />;
  }
  const { metrics, calculatedAt } = currentCalculation;
  const percent = (value: number | null) => value === null ? "Unavailable" : `${(value * 100).toFixed(2)}%`;
  const decimal = (value: number | null) => value === null ? "Unavailable" : value.toFixed(4);
  return (
    <section className="graph-analytics" aria-labelledby="graph-analytics-heading">
      <header className="graph-analytics-header">
        <div>
          <h3 id="graph-analytics-heading">Indexed graph metrics</h3>
          <p>Release {datasetReleaseId} · {scopeLabel} · Calculated {calculatedAt ? new Date(calculatedAt).toLocaleString() : "when this view opened"}</p>
        </div>
      </header>
      <p className="graph-analytics-definition">
        All measures use the directed citing work → cited work edges whose endpoints are in this loaded scope. A missing edge means unobserved in this release and scope. PageRank and betweenness use directed unweighted edges; communities use a deterministic greedy modularity partition of the undirected projection. The calculations are deterministic and use no random seed.
      </p>
      <div className="graph-analytics-cards">
        <article><span>Works</span><strong>{metrics.nodeCount.toLocaleString()}</strong><small>Unique loaded works</small></article>
        <article><span>Observed edges</span><strong>{metrics.edgeCount.toLocaleString()}</strong><small>Distinct in-scope references</small></article>
        <article><span>Directed density</span><strong>{percent(metrics.density)}</strong><small>Edges ÷ n(n−1)</small></article>
        <article><span>Weak components</span><strong>{metrics.weakComponentCount.toLocaleString()}</strong><small>Undirected connectivity</small></article>
        <article><span>Mean citation age</span><strong>{metrics.meanCitationAge === null ? "Unavailable" : `${metrics.meanCitationAge.toFixed(1)} years`}</strong><small>Year known on {metrics.citationAgeCoverage} edges</small></article>
        <article><span>Mean local clustering</span><strong>{decimal(metrics.clusteringMean)}</strong><small>Defined for {metrics.clusteringCoverage} works with at least two neighbors</small></article>
        <article><span>Directed degree assortativity</span><strong>{decimal(metrics.degreeAssortativity)}</strong><small>Pearson correlation: citer out-degree vs cited in-degree</small></article>
        <article><span>Chronology anomalies</span><strong>{metrics.chronologyAnomalies.toLocaleString()}</strong><small>Known-year edges where citing year precedes cited year</small></article>
      </div>
      <div className="graph-analytics-section">
        <h4>Degree distribution</h4>
        <p>Total degree is in-degree plus out-degree for distinct edges in this scope.</p>
        <div className="chart-data-scroll" role="region" aria-label="In-scope degree distribution" tabIndex={0}>
          <table className="comparison-table"><caption>Number of works at each total degree</caption><thead><tr><th scope="col">Total degree</th><th scope="col">Works</th></tr></thead>
            <tbody>{metrics.degreeDistribution.map((entry) => <tr key={entry.degree}><th scope="row">{entry.degree}</th><td>{entry.nodes}</td></tr>)}</tbody>
          </table>
        </div>
      </div>
      <div className="graph-analytics-section">
        <h4>Component and community sizes</h4>
        <p>Weak components use undirected connectivity; modularity communities are a separate deterministic partition.</p>
        <div className="chart-data-scroll" role="region" aria-label="Component and community size distribution" tabIndex={0}>
          <table className="comparison-table"><caption>Group sizes in the current indexed graph scope</caption><thead><tr><th scope="col">Partition</th><th scope="col">Group</th><th scope="col">Works</th></tr></thead><tbody>
            {metrics.componentSizes.map((size, index) => <tr key={`component:${index}`}><th scope="row">Weak component</th><td>{index + 1}</td><td>{size}</td></tr>)}
            {metrics.communitySizes.map((community) => <tr key={`community:${community.community}`}><th scope="row">Modularity community</th><td>{community.community}</td><td>{community.size}</td></tr>)}
          </tbody></table>
        </div>
      </div>
      <div className="graph-analytics-section">
        <h4>Work-level centrality and communities</h4>
        <p>PageRank uses damping 0.85 with a maximum of 100 iterations; betweenness is normalized directed Brandes centrality. Clustering uses neighbor pairs in the undirected projection. Citation age is citing publication year minus cited publication year; the median is {metrics.medianCitationAge === null ? "unavailable" : `${metrics.medianCitationAge.toFixed(1)} years`} across {metrics.citationAgeCoverage} edges with both years.</p>
        <div className="chart-data-scroll" role="region" aria-label="Work-level graph analytics" tabIndex={0}>
          <table className="comparison-table"><caption>Works sorted by directed PageRank</caption><thead><tr><th scope="col">Publication</th><th scope="col">In-degree</th><th scope="col">Out-degree</th><th scope="col">PageRank</th><th scope="col">Betweenness</th><th scope="col">Clustering</th><th scope="col">Community</th></tr></thead>
            <tbody>{metrics.nodes.map((node) => <tr key={node.id}><th scope="row">{node.title || node.id}</th><td>{node.inDegree}</td><td>{node.outDegree}</td><td>{node.pageRank.toFixed(6)}</td><td>{node.betweenness.toFixed(6)}</td><td>{decimal(node.clustering)}</td><td>{node.community}</td></tr>)}</tbody>
          </table>
        </div>
      </div>
      <div className="graph-analytics-section">
        <h4>Cross-community citation edges</h4>
        <p>Communities are merged by positive modularity gain on the undirected projection. Counts below retain the original citation direction.</p>
        {metrics.crossCommunityEdges.length ? (
          <div className="chart-data-scroll" role="region" aria-label="Cross-community citation edges" tabIndex={0}>
            <table className="comparison-table"><caption>Directed edges between modularity communities</caption><thead><tr><th scope="col">Citing community</th><th scope="col">Cited community</th><th scope="col">Observed edges</th></tr></thead><tbody>{metrics.crossCommunityEdges.map((edge) => <tr key={`${edge.fromCommunity}:${edge.toCommunity}`}><th scope="row">{edge.fromCommunity}</th><td>{edge.toCommunity}</td><td>{edge.edgeCount}</td></tr>)}</tbody></table>
          </div>
        ) : <ChartEmpty message="No in-scope citation edges cross the computed community partition." />}
      </div>
      <p className="graph-analytics-limitation">This release has no temporal edge history or documented citation-burst baseline. Temporal change and burst scores are therefore unavailable. Community labels and all metrics apply to this loaded scope only.</p>
    </section>
  );
}

export function ResearchCharts({
  works,
  selectedId,
  onSelect,
  renderNetwork,
  scopeLabel,
  comparisonWorks,
  comparisonGraphWorks,
  comparisonIds,
  onComparisonIdsChange,
  query,
  source,
  retrievedAt,
  datasetReleaseId,
  filters,
  mode,
  onModeChange,
}: {
  works: ChartWork[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  renderNetwork: () => ReactNode;
  scopeLabel: string;
  comparisonWorks: ComparisonWork[];
  comparisonGraphWorks: ComparisonWork[];
  comparisonIds: string[];
  onComparisonIdsChange: (ids: string[]) => void;
  query: string;
  source: string;
  retrievedAt: string | null;
  datasetReleaseId: string | null;
  filters: string;
  mode: ChartMode;
  onModeChange: (mode: ChartMode) => void;
}) {
  const hasVenuePairs = useMemo(() => {
    const ids = new Set(works.map((work) => work.id));
    return works.some(
      (work) =>
        work.venue &&
        work.referencedWorks.some((id) => ids.has(id) && byVenue(works, id)),
    );
  }, [works]);
  const hasMetadataPaths = works.some(
    (work) => work.venue && work.topics?.length && work.authors.length,
  );
  const relationshipMetrics = useMemo(
    () => deriveCitationRelationshipMetrics(works),
    [works],
  );
  const pathScopeKey = works
    .map((work) => `${work.id}:${work.referencedWorks.length}`)
    .join("|");

  return (
    <>
      <div
        className="chart-tabs"
        role="group"
        aria-label="Research visualizations"
      >
        {modeDetails.map(({ id, label, Icon }) => (
          <button
            key={id}
            type="button"
            aria-pressed={mode === id}
            className={mode === id ? "chart-tab active" : "chart-tab"}
            onClick={() => onModeChange(id)}
          >
            <Icon size={14} />
            {label}
          </button>
        ))}
      </div>
      <div className="chart-view" aria-live="polite">
        {mode === "network" ? renderNetwork() : null}
        {mode === "timeline" ? (
          <Timeline works={works} selectedId={selectedId} onSelect={onSelect} />
        ) : null}
        {mode === "flows" ? <VenueFlows works={works} /> : null}
        {mode === "metadata" ? (
          <EvidenceGraph
            works={works}
            selectedId={selectedId}
            onSelect={onSelect}
          />
        ) : null}
        {mode === "alluvial" ? <AuthorTopicVenueFlow works={works} /> : null}
        {mode === "textmap" ? (
          <TextMap works={works} selectedId={selectedId} onSelect={onSelect} />
        ) : null}
        {mode === "distribution" ? (
          <CitationDistribution works={works} />
        ) : null}
        {mode === "relationships" ? (
          <SharedRelationships
            coCitation={relationshipMetrics.coCitation}
            bibliographicCoupling={relationshipMetrics.bibliographicCoupling}
            works={works}
          />
        ) : null}
        {mode === "paths" ? (
          <CitationPathView
            key={`${selectedId ?? ""}:${pathScopeKey}`}
            works={works}
            selectedId={selectedId}
          />
        ) : null}
        {mode === "communities" ? (
          <CommunityAnalysisView
            works={works}
            selectedId={selectedId}
            onSelect={onSelect}
            scopeLabel={scopeLabel}
          />
        ) : null}
        {mode === "analytics" ? (
          <GraphAnalyticsView works={works} datasetReleaseId={datasetReleaseId} scopeLabel={scopeLabel} />
        ) : null}
        {mode === "comparison" ? (
          <PublicationComparisonView
            comparisonWorks={comparisonWorks}
            graphWorks={comparisonGraphWorks}
            comparisonIds={comparisonIds}
            onComparisonIdsChange={onComparisonIdsChange}
            selectedId={selectedId}
            onSelect={onSelect}
            query={query}
            source={source}
            retrievedAt={retrievedAt}
            datasetReleaseId={datasetReleaseId}
            scopeLabel={scopeLabel}
            filters={filters}
          />
        ) : null}
        <WorkDataTable
          works={works}
          selectedId={selectedId}
          onSelect={onSelect}
          label={`Select ${modeDetails.find((item) => item.id === mode)?.label ?? "chart"} publications and observed citation links from a table`}
        />
      </div>
      <p className="chart-provenance">
        {mode === "timeline"
          ? "Only citation links between returned works are drawn; a missing line does not establish that no citation exists."
          : null}
        {mode === "flows"
          ? hasVenuePairs
            ? "Flows aggregate observed citation edges by OpenAlex publication venue. Only returned works with venue data are included."
            : "Venue flows need returned citing and cited works with venue metadata; expand a citation neighborhood to add more records."
          : null}
        {mode === "metadata"
          ? "Solid arrows are observed citation links. Topic and venue connectors show metadata reported for each returned work; exact display names are grouped."
          : null}
        {mode === "alluvial"
          ? hasMetadataPaths
            ? "Paths summarize author, topic, and venue metadata on returned records; they do not represent citations. Authors lacking provider IDs remain separate per work."
            : "No returned record currently has all three fields. No paths are inferred for missing metadata."
          : null}
        {mode === "textmap"
          ? "This is a small, local TF-IDF projection of returned titles and abstracts, not SPECTER2 or a corpus-wide semantic embedding. Similarity is shown as a separate edge type and never becomes a citation."
          : null}
        {mode === "distribution"
          ? "Counts are reported by OpenAlex and can include works outside this view. They are not a measure of research quality."
          : null}
        {mode === "relationships"
          ? "Co-citation counts use citing works returned in this view. Bibliographic coupling uses OpenAlex reference IDs reported on returned works, including references to works outside this view. A pair omitted from either table may reflect partial source or graph coverage; it does not establish that the relationship is absent from the full corpus."
          : null}
        {mode === "paths"
          ? "Path results use only explicit citation edges whose endpoints are loaded. A complete search means complete within the loaded graph and configured limits, not proof about the full indexed corpus."
          : null}
        {mode === "communities"
          ? "Communities are deterministic weak components inferred from observed citation links. Topic and venue flows use source-provided classifications and are scoped to the current visible works and active release or live result set."
          : null}
        {mode === "comparison"
          ? "Provider citation totals are external counts; observed edges and neighborhood comparisons are limited to explicit reference records and the stated graph scope. Semantic similarity is unavailable without stored embeddings."
          : null}
        {mode === "network"
          ? "Directed links come from OpenAlex reference records among loaded works."
          : null}
      </p>
    </>
  );
}

function byVenue(works: ChartWork[], id: string) {
  return works.find((work) => work.id === id)?.venue;
}
