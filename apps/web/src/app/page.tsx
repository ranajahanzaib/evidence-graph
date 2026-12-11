"use client";

import type { DirectedGraph } from "graphology";
import {
  ArrowDownLeft,
  ArrowUpRight,
  BarChart3,
  BookOpen,
  Check,
  ChevronDown,
  CircleHelp,
  Command,
  Compass,
  Database,
  ExternalLink,
  FileDown,
  Filter,
  GitBranch,
  LoaderCircle,
  Moon,
  Network,
  Search,
  Sparkles,
  Sun,
  Upload,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import type { FormEvent } from "react";
import type Sigma from "sigma";
import { extremityArrow, layerPlain, pathLine } from "sigma/rendering";
import { ResearchCharts, WorkDataTable, type ChartMode } from "./research-charts";
import { PaperProfile } from "./paper-profile";
import { EntityProfile } from "./entity-profile";
import {
  appendSearchFilters,
  describeSearchFilters,
  defaultSearchFilters,
  hasSearchFilters,
  readSearchFilters,
  validateSearchFilters,
  type SearchFilters,
} from "./search-filters";
import {
  createExportArtifact,
  exportEdges,
  MAX_EXPORT_EDGES,
  MAX_EXPORT_WORKS,
  type ExportWork,
} from "./export-formats";
import {
  encodeWorkspaceLibrary,
  getEmptyWorkspaceLibrarySnapshot,
  getWorkspaceLibrarySnapshot,
  MAX_GRAPH_WORKS,
  MAX_WORKSPACE_FILE_BYTES,
  parseWorkspaceLibrary,
  subscribeWorkspaceLibrary,
  type LocalCollection,
  type LocalWorkspaceLibrary,
  type SavedWorkspace,
  writeWorkspaceLibrary,
} from "./workspace-storage";

type Work = {
  id: string;
  sourceId?: string;
  doi: string | null;
  title: string;
  year: number | null;
  type: string | null;
  providerCitedByCount: number | null;
  authors: string[];
  authorEntities?: Array<{ id: string | null; name: string }>;
  institutionEntities?: Array<{ id: string; name: string }>;
  topics?: string[];
  topicEntities?: Array<{ id: string; name: string }>;
  venue: string | null;
  openAccess: boolean | null;
  retracted: boolean | null;
  language?: string | null;
  hasAbstract?: boolean | null;
  hasFullText?: boolean | null;
  referencedWorks: string[];
  abstract: string | null;
};

type SearchResponse = {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  total: number | null;
  page?: number;
  perPage?: number;
  retrieval?: {
    requestedMode: "keyword" | "semantic" | "hybrid";
    usedMode: string;
    reason?: string;
    method: string;
    embeddingSpaceId?: string;
    evaluation?: { metric: string; k: number; value: number };
  };
  rankingEvidence?: Array<{
    workId: string;
    keywordRank?: number;
    semanticRank?: number;
    keywordScore?: number;
    cosineSimilarity?: number;
    rrfScore?: number;
  }>;
  works: Work[];
};

type RelationshipResponse = Pick<
  SearchResponse,
  "source" | "retrievedAt" | "datasetReleaseId" | "total" | "works"
> & {
  availableCount?: number;
  returnedCount?: number;
  selectionStrategy?: string;
  nextCursor?: string | null;
};

type CitationContext = {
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
};

type CitationContextResponse = {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  total: number;
  contexts: CitationContext[];
};
type CitationContextState = {
  workId: string;
  direction: "references" | "citations";
  response: CitationContextResponse;
};
type CitationContextError = {
  workId: string;
  direction: "references" | "citations";
  message: string;
};

type ExpansionInfo = {
  total: number;
  nextOffset: number;
  nextCursor?: string | null;
  loaded: number;
  source: string;
  availableCount?: number;
  returnedCount?: number;
  selectionStrategy?: string;
};

const suggestions = [
  "retrieval augmented generation",
  "protein language models",
  "CRISPR gene editing",
];
const shortId = (id: string) => id.split("/").at(-1) ?? id;
type CameraView = { x: number; y: number; ratio: number; angle: number };
type GraphNodePosition = { id: string; x: number; y: number };
type SavedGraphLayout = { selectedId: string | null; nodes: GraphNodePosition[] };
const DEFAULT_CAMERA: CameraView = { x: 0.5, y: 0.5, ratio: 1, angle: 0 };
function deriveGraphNodeLayout(works: Work[], selectedId: string | null): GraphNodePosition[] {
  const selected = works.find((work) => work.id === selectedId);
  const neighborIds = new Set(selected?.referencedWorks ?? []);
  works.forEach((work) => { if (work.referencedWorks.includes(selectedId ?? "")) neighborIds.add(work.id); });
  const neighbors = works.filter((work) => work.id !== selectedId && neighborIds.has(work.id)).sort((a, b) => a.id.localeCompare(b.id));
  const others = works.filter((work) => work.id !== selectedId && !neighborIds.has(work.id)).sort((a, b) => a.id.localeCompare(b.id));
  const positions = new Map<string, GraphNodePosition>();
  const placeOnRing = (group: Work[], radius: number, phase: number) => group.forEach((work, index) => {
    const angle = (index / group.length) * Math.PI * 2 + phase;
    positions.set(work.id, { id: work.id, x: Math.cos(angle) * radius, y: Math.sin(angle) * radius });
  });
  if (selected) {
    positions.set(selected.id, { id: selected.id, x: 0, y: 0 });
    placeOnRing(neighbors, 175, -Math.PI / 2);
    placeOnRing(others, 320, -Math.PI / 2);
  } else {
    const ordered = [...works].sort((a, b) => a.id.localeCompare(b.id));
    const radius = ordered.length === 1 ? 0 : 160;
    ordered.forEach((work, index) => {
      const angle = (index / ordered.length) * Math.PI * 2 - Math.PI / 2;
      positions.set(work.id, { id: work.id, x: Math.cos(angle) * radius, y: Math.sin(angle) * radius });
    });
  }
  return works.map((work) => positions.get(work.id)!).filter(Boolean);
}
const doiUrl = (doi: string | null) => {
  if (!doi) return null;
  if (/^https?:\/\//i.test(doi)) {
    try {
      const url = new URL(doi);
      return url.protocol === "https:" &&
        ["doi.org", "dx.doi.org"].includes(url.hostname) &&
        !url.username &&
        !url.password
        ? url.toString()
        : null;
    } catch {
      return null;
    }
  }
  if (!/^10\.\d{4,9}\/.+$/i.test(doi)) return null;
  const encodedDoi = doi.split("/").map(encodeURIComponent).join("/");
  return `https://doi.org/${encodedDoi}`;
};
const openAlexSourceUrl = (sourceId: string | undefined) => {
  if (!sourceId) return null;
  try {
    const url = new URL(sourceId);
    return url.protocol === "https:" &&
      url.hostname === "openalex.org" &&
      !url.username &&
      !url.password &&
      /^\/[A-Z]\d+$/i.test(url.pathname) &&
      !url.search &&
      !url.hash
      ? url.toString()
      : null;
  } catch {
    return null;
  }
};

async function fetchPublications(searchTerm: string, filters: SearchFilters): Promise<SearchResponse> {
  const params = appendSearchFilters(new URLSearchParams({ q: searchTerm, limit: "24" }), filters);
  params.set("page", String(filters.page));
  const result = await fetch(`/api/search?${params}`, { cache: "no-store" });
  const body = await result.json();
  if (!result.ok) throw new Error(body.error ?? "Search failed.");
  return body as SearchResponse;
}

function GraphCanvas({
  works,
  selectedId,
  onSelect,
  dark,
  cameraState,
  onCameraStateChange,
  savedLayout,
}: {
  works: Work[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  dark: boolean;
  cameraState: CameraView;
  onCameraStateChange: (state: CameraView) => void;
  savedLayout: SavedGraphLayout | null;
}) {
  const host = useRef<HTMLDivElement>(null);
  const renderer = useRef<Sigma | null>(null);

  useEffect(() => {
    let cancelled = false;
    let graph: DirectedGraph | null = null;
    const mount = async () => {
      if (!host.current || works.length === 0) return;
      const [{ default: SigmaRenderer }, { DirectedGraph }] = await Promise.all(
        [import("sigma"), import("graphology")],
      );
      if (cancelled || !host.current) return;
      graph = new DirectedGraph();
      const computedLayout = deriveGraphNodeLayout(works, selectedId);
      const canRestoreLayout = savedLayout?.selectedId === selectedId && savedLayout.nodes.length === works.length && works.every((work) => savedLayout.nodes.some((node) => node.id === work.id));
      const nodePositions = new Map((canRestoreLayout ? savedLayout!.nodes : computedLayout).map((node) => [node.id, node]));
      works.forEach((work) => {
        const position = nodePositions.get(work.id)!;
        graph!.addNode(work.id, {
          x: position.x,
          y: position.y,
          size: work.id === selectedId ? 5 : 2,
          color: work.id === selectedId ? "#d7774a" : dark ? "#89ad9c" : "#668b81",
          label: work.title,
        });
      });
      const edgeAlpha =
        works.length > 48 ? 0.11 : works.length > 24 ? 0.18 : 0.3;
      const edgeColor = dark
        ? `rgba(137, 173, 156, ${edgeAlpha})`
        : `rgba(66, 105, 94, ${edgeAlpha})`;
      const ids = new Set(works.map((work) => work.id));
      works.forEach((work) => {
        work.referencedWorks.forEach((target) => {
          if (
            ids.has(target) &&
            target !== work.id &&
            !graph!.hasDirectedEdge(work.id, target)
          ) {
            graph!.addDirectedEdge(work.id, target, {
              size: 0.6,
              color: edgeColor,
            });
          }
        });
      });
      const instance = new SigmaRenderer(graph, host.current, {
        primitives: {
          edges: {
            paths: [pathLine()],
            extremities: [extremityArrow()],
            layers: [layerPlain()],
          },
        },
        settings: {
          renderLabels: true,
          stagePadding: 38,
          minCameraRatio: 0.2,
          maxCameraRatio: 4,
        },
        styles: {
          nodes: {
            labelColor: dark ? "#d9e3dc" : "#43564f",
            labelFont: "Arial, sans-serif",
            labelSize: 11,
          },
          edges: [
            {
              color: edgeColor,
              size: 0.6,
              head: "arrow",
            },
          ],
        },
      });
      instance.getCamera().setState(cameraState);
      instance.getCamera().on("updated", (state) => onCameraStateChange({ x: state.x, y: state.y, ratio: state.ratio, angle: state.angle }));
      instance.on("clickNode", ({ node }) => onSelect(node));
      renderer.current = instance;
    };
    void mount();
    return () => {
      cancelled = true;
      renderer.current?.kill();
      renderer.current = null;
      graph?.clear();
    };
  }, [works, selectedId, onSelect, dark, cameraState, onCameraStateChange, savedLayout]);

  if (!works.length) {
    return (
      <div className="graph-empty">
        <div className="empty-orbit orbit-one" />
        <div className="empty-orbit orbit-two" />
        <div className="empty-orbit orbit-three" />
        <div className="empty-center">
          <Network size={21} />
          <span>
            Search to map
            <br />
            citation links
          </span>
        </div>
      </div>
    );
  }
  return (
    <div
      className="sigma-host"
      ref={host}
      role="img"
      aria-label="Citation graph. Select a node to inspect its paper."
      aria-describedby="graph-note"
    />
  );
}

export default function Home() {
  const pathname = useSyncExternalStore(
    (onChange) => {
      window.addEventListener("popstate", onChange);
      return () => window.removeEventListener("popstate", onChange);
    },
    () => window.location.pathname,
    () => "/",
  );
  const profileMatch = pathname.match(/^\/paper\/([^/]+)\/?$/);
  const entityMatch = pathname.match(/^\/(author|institution|topic)\/([^/]+)\/?$/);
  let profileIdentifier: string | null = null;
  if (profileMatch) {
    try {
      profileIdentifier = decodeURIComponent(profileMatch[1]);
    } catch {
      profileIdentifier = profileMatch[1];
    }
  }
  let entityIdentifier: string | null = null;
  if (entityMatch) {
    try {
      entityIdentifier = decodeURIComponent(entityMatch[2]);
    } catch {
      entityIdentifier = entityMatch[2];
    }
  }
  const [query, setQuery] = useState("");
  const [response, setResponse] = useState<SearchResponse | null>(null);
  const [expandedWorks, setExpandedWorks] = useState<Work[]>([]);
  const [expansionInfo, setExpansionInfo] = useState<
    Record<string, ExpansionInfo>
  >({});
  const [expanding, setExpanding] = useState<string | null>(null);
  const [expansionError, setExpansionError] = useState<string | null>(null);
  const [expansionErrorDirection, setExpansionErrorDirection] = useState<
    "references" | "citations" | null
  >(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const relationshipExpansionController = useRef<AbortController | null>(null);
  const [contextDirection, setContextDirection] = useState<"references" | "citations">("references");
  const [citationContextState, setCitationContextState] = useState<CitationContextState | null>(null);
  const [citationContextsError, setCitationContextsError] = useState<CitationContextError | null>(null);
  const [citationContextsMoreLoading, setCitationContextsMoreLoading] = useState(false);
  const [comparisonIds, setComparisonIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showAbstract, setShowAbstract] = useState(false);
  const [dark, setDark] = useState(false);
  const workspaceLibrary = useSyncExternalStore(subscribeWorkspaceLibrary, getWorkspaceLibrarySnapshot, getEmptyWorkspaceLibrarySnapshot);
  const [chartMode, setChartMode] = useState<ChartMode>("network");
  const [savedGraphLayout, setSavedGraphLayout] = useState<SavedGraphLayout | null>(null);
  const [, setGraphCameraRevision] = useState(0);
  const graphCameraRef = useRef<CameraView>(DEFAULT_CAMERA);
  const onGraphCameraChange = useCallback((state: CameraView) => { graphCameraRef.current = state; }, []);
  const [workspaceMessage, setWorkspaceMessage] = useState<string | null>(null);
  const setWorkspaceLibrary = (update: LocalWorkspaceLibrary | ((library: LocalWorkspaceLibrary) => LocalWorkspaceLibrary)) => {
    try {
      const previous = getWorkspaceLibrarySnapshot();
      writeWorkspaceLibrary(window.localStorage, typeof update === "function" ? update(previous) : update);
      return true;
    } catch {
      setWorkspaceMessage("Local storage is full. Export a workspace file or remove old sessions.");
      return false;
    }
  };
  const [newCollectionName, setNewCollectionName] = useState("");
  const [newCollectionTags, setNewCollectionTags] = useState("");
  const [newWorkspaceName, setNewWorkspaceName] = useState("");
  const [collectionSort, setCollectionSort] = useState<"updated" | "name" | "tag">("updated");
  const workspaceFileInput = useRef<HTMLInputElement>(null);
  const [showFilters, setShowFilters] = useState(false);
  const [searchFilters, setSearchFilters] = useState<SearchFilters>(defaultSearchFilters);
  const [notice, setNotice] = useState<string | null>(null);
  const [exportNotice, setExportNotice] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const initialSearch = useRef(
    typeof window === "undefined" ? "" : window.location.search,
  );
  const graphWorks = useMemo(() => {
    const works = new Map<string, Work>();
    for (const work of [...(response?.works ?? []), ...expandedWorks]) {
      works.set(work.id, work);
    }
    return [...works.values()];
  }, [expandedWorks, response]);
  const selected = graphWorks.find((work) => work.id === selectedId) ?? null;
  const citationContextResponse = citationContextState?.workId === selectedId && citationContextState.direction === contextDirection
    ? citationContextState.response
    : null;
  const citationContextsErrorMessage = citationContextsError?.workId === selectedId && citationContextsError.direction === contextDirection
    ? citationContextsError.message
    : null;
  const selectedIsSearchResult = Boolean(
    response?.works.some((work) => work.id === selectedId),
  );
  const pageWorks = useMemo(() => {
    const works = [...(response?.works ?? [])];
    if (searchFilters.sort === "title") {
      works.sort((a, b) => a.title.localeCompare(b.title) * (searchFilters.sortDirection === "asc" ? 1 : -1));
    }
    return works;
  }, [response, searchFilters.sort, searchFilters.sortDirection]);
  const totalPages = response?.total === null || response?.total === undefined
    ? null
    : Math.max(1, Math.ceil(response.total / (response.perPage ?? 24)));
  const visibleWorks = useMemo(() => {
    if (!response) return [];
    return graphWorks.filter((work) => {
      if (searchFilters.openAccess === "true" && work.openAccess !== true) return false;
      if (searchFilters.openAccess === "false" && work.openAccess !== false) return false;
      if (searchFilters.fromDate && (work.year === null || work.year < Number(searchFilters.fromDate.slice(0, 4)))) return false;
      if (searchFilters.toDate && (work.year === null || work.year > Number(searchFilters.toDate.slice(0, 4)))) return false;
      return true;
    });
  }, [response, graphWorks, searchFilters.openAccess, searchFilters.fromDate, searchFilters.toDate]);
  const graphSources = [
    ...new Set(
      [response?.source, ...Object.values(expansionInfo).map((info) => info.source)].filter(
        (value): value is string => Boolean(value),
      ),
    ),
  ];
  const graphScopeLabel = response
    ? `Release ID ${response.datasetReleaseId ?? "unavailable"}; sources represented: ${graphSources.join(", ") || "unavailable"}`
    : "No active search scope";
  const citationEdges = useMemo(() => {
    if (!response) return 0;
    const ids = new Set(visibleWorks.map((work) => work.id));
    return visibleWorks.reduce(
      (sum, work) =>
        sum +
        work.referencedWorks.filter((id) => ids.has(id) && id !== work.id)
          .length,
      0,
    );
  }, [response, visibleWorks]);
  const exportEdgeCount = useMemo(() => exportEdges(visibleWorks as ExportWork[]).length, [visibleWorks]);
  const linkedPapers = useMemo(() => {
    if (!selected || !response) return [];
    const refIds = new Set(selected.referencedWorks);
    return visibleWorks.filter(
      (work) =>
        work.id !== selected.id &&
        (refIds.has(work.id) || work.referencedWorks.includes(selected.id)),
    );
  }, [response, selected, visibleWorks]);

  useEffect(() => {
    if (!selectedId) return;
    const controller = new AbortController();
    const params = new URLSearchParams({
      workId: selectedId,
      direction: contextDirection,
      limit: "24",
      offset: "0",
    });
    void fetch(`/api/citation-contexts?${params}`, { signal: controller.signal, cache: "no-store" })
      .then(async (result) => {
        const body = await result.json();
        if (!result.ok) throw new Error(body.error ?? "Citation contexts are unavailable.");
        return body as CitationContextResponse;
      })
      .then((response) => {
        setCitationContextState({ workId: selectedId, direction: contextDirection, response });
        setCitationContextsError(null);
      })
      .catch((reason: unknown) => {
        if (controller.signal.aborted) return;
        setCitationContextsError({ workId: selectedId, direction: contextDirection,
          message: reason instanceof Error ? reason.message : "Citation contexts are unavailable." });
      });
    return () => controller.abort();
  }, [selectedId, contextDirection]);

  const loadMoreCitationContexts = async () => {
    if (!selectedId || !citationContextResponse || citationContextsMoreLoading) return;
    setCitationContextsMoreLoading(true);
    try {
      const params = new URLSearchParams({
        workId: selectedId,
        direction: contextDirection,
        limit: "24",
        offset: String(citationContextResponse.contexts.length),
      });
      const result = await fetch(`/api/citation-contexts?${params}`, { cache: "no-store" });
      const body = await result.json();
      if (!result.ok) throw new Error(body.error ?? "More citation contexts are unavailable.");
      const next = body as CitationContextResponse;
      setCitationContextState((current) => current ? {
        ...current,
        response: { ...next, contexts: [...current.response.contexts, ...next.contexts] },
      } : { workId: selectedId, direction: contextDirection, response: next });
      setCitationContextsError(null);
    } catch (reason) {
      setCitationContextsError({ workId: selectedId, direction: contextDirection,
        message: reason instanceof Error ? reason.message : "More citation contexts are unavailable." });
    } finally {
      setCitationContextsMoreLoading(false);
    }
  };

  const writeSearchUrl = (searchTerm: string, filters: SearchFilters) => {
    const params = appendSearchFilters(new URLSearchParams(), filters);
    if (searchTerm) params.set("q", searchTerm);
    const url = `${window.location.pathname}?${params.toString()}`;
    window.history.pushState(null, "", url);
  };

  const runSearch = async (searchTerm = query, page = 1, filterOverride?: SearchFilters) => {
    const normalized = searchTerm.trim();
    const startingFilters = filterOverride ?? searchFilters;
    const possibleDoi = normalized.replace(/^https?:\/\/(dx\.)?doi\.org\//i, "");
    const filters = {
      ...startingFilters,
      identifier: startingFilters.identifier || (/^10\.\d{4,9}\/[^\s?#,|]+$/i.test(possibleDoi) ? possibleDoi : ""),
      page,
    };
    const validation = validateSearchFilters(filters);
    if (validation) {
      setError(validation);
      return;
    }
    if (normalized.length < 2 && !filters.identifier) {
      setError(
        "Enter at least two characters or provide a DOI.",
      );
      input.current?.focus();
      return;
    }
    if (normalized.length > 240) {
      setError("Search text must be 240 characters or fewer.");
      input.current?.focus();
      return;
    }
    const requestQuery = normalized || filters.identifier;
    setQuery(requestQuery);
    setSearchFilters(filters);
    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const data = await fetchPublications(normalized, filters);
      setResponse(data);
      setExpandedWorks([]);
      setExpansionInfo({});
      setExpansionError(null);
      setExpansionErrorDirection(null);
      setSelectedId(data.works[0]?.id ?? null);
      setComparisonIds([]);
      setShowAbstract(false);
      writeSearchUrl(normalized, filters);
    } catch (issue) {
      setError(
        issue instanceof Error
          ? issue.message
          : "Search failed. Please try again.",
      );
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        input.current?.focus();
      }
      if (event.key === "Escape") input.current?.blur();
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, []);

  const expandRelationships = async (direction: "references" | "citations") => {
    if (!selected || graphWorks.length >= MAX_GRAPH_WORKS) return;
    const key = `${selected.id}:${direction}`;
    const current = expansionInfo[key];
    const offset = current?.nextOffset ?? 0;
    const indexedPaging =
      current?.selectionStrategy === "work_id_ascending" &&
      current.nextCursor !== undefined;
    const cursor = indexedPaging ? current?.nextCursor : undefined;
    if (
      current &&
      (indexedPaging
        ? !cursor
        : offset >= current.total || offset >= 200)
    ) return;
    const limit =
      direction === "citations"
        ? 24
        : Math.min(24, Math.max(1, (current?.total ?? 24) - offset));
    if (limit <= 0) return;
    const controller = new AbortController();
    relationshipExpansionController.current?.abort();
    relationshipExpansionController.current = controller;
    setExpanding(key);
    setExpansionError(null);
    setExpansionErrorDirection(null);
    try {
      const params = new URLSearchParams({
        workId: selected.id,
        direction,
        limit: String(limit),
      });
      if (cursor) params.set("cursor", cursor);
      else params.set("offset", String(offset));
      if (selected.sourceId) params.set("sourceId", selected.sourceId);
      const result = await fetch(`/api/relationships?${params}`, {
        cache: "no-store",
        signal: controller.signal,
      });
      const body = (await result.json()) as
        RelationshipResponse | { error?: string };
      if (controller.signal.aborted) return;
      if (!result.ok || !("works" in body)) {
        throw new Error("error" in body ? body.error : undefined);
      }
      const knownWorkIds = new Set(graphWorks.map((work) => work.id));
      const newWorkIds = new Set(
        body.works
          .filter((work) => !knownWorkIds.has(work.id))
          .map((work) => work.id),
      );
      const newWorks = newWorkIds.size;
      const remainingSlots = Math.max(0, MAX_GRAPH_WORKS - graphWorks.length);
      const addedCount = Math.min(newWorks, remainingSlots);
      const stoppedAtGraphLimit = newWorks > remainingSlots;
      setExpandedWorks((previous) => {
        const byId = new Map(previous.map((work) => [work.id, work]));
        let slots = remainingSlots;
        for (const work of body.works) {
          if (!knownWorkIds.has(work.id) && !byId.has(work.id)) {
            if (slots <= 0) continue;
            slots -= 1;
          }
          byId.set(work.id, work);
        }
        return [...byId.values()];
      });
      setExpansionInfo((previous) => ({
        ...previous,
        [key]: {
          total: body.total ?? 0,
          nextOffset: offset + limit,
          nextCursor: body.nextCursor,
          loaded: (previous[key]?.loaded ?? 0) + body.works.length,
          source: body.source,
          availableCount: body.availableCount,
          returnedCount: body.returnedCount,
          selectionStrategy: body.selectionStrategy,
        },
      }));
      const relationName =
        direction === "references" ? "referenced works" : "citing works";
      const indexedScope = body.source.toLowerCase().includes("indexed");
      setNotice(
        stoppedAtGraphLimit || graphWorks.length + addedCount >= MAX_GRAPH_WORKS
          ? `Graph reached the ${MAX_GRAPH_WORKS}-work limit. Further neighborhood expansion is stopped for this search.`
          : body.total === 0
          ? indexedScope
            ? `No ${relationName} were found in this indexed release. Relationships outside the release are not represented.`
            : `${body.source} returned no ${relationName} for this work; provider coverage may be incomplete.`
          : body.works.length === 0
            ? `No ${relationName} records were returned on this page. Missing records may reflect source coverage.`
            : addedCount
              ? `Added ${addedCount} ${relationName} to the graph.`
              : `All ${relationName} on this page are already in the graph.`,
      );
      window.setTimeout(() => setNotice(null), 2600);
    } catch (issue) {
      if (controller.signal.aborted) return;
      setExpansionError(
        issue instanceof Error
          ? issue.message
          : "This citation neighborhood could not be loaded.",
      );
      setExpansionErrorDirection(direction);
    } finally {
      if (relationshipExpansionController.current === controller) {
        relationshipExpansionController.current = null;
        setExpanding(null);
      }
    }
  };

  useEffect(() => () => relationshipExpansionController.current?.abort(), [selectedId]);

  useEffect(() => {
    const params = new URLSearchParams(initialSearch.current);
    const initialQuery = params.get("q")?.trim();
    const initialFilters = readSearchFilters(params);
    setSearchFilters(initialFilters);
    const requestedWork = params.get("work");
    const requestedComparison = params
      .getAll("compare")
      .slice(0, 4)
      .filter((id) => id.length > 0 && id.length <= 256 && !/[\u0000-\u001f\u007f]/.test(id));
    setComparisonIds(requestedComparison);
    if ((!initialQuery || initialQuery.length < 2) && !initialFilters.identifier) return;
    const validation = validateSearchFilters(initialFilters);
    if (validation) {
      setError(validation);
      return;
    }
    const requestQuery = initialQuery ?? "";
    setQuery(requestQuery || initialFilters.identifier);
    setLoading(true);
    void fetchPublications(requestQuery, initialFilters)
      .then((data) => {
        setResponse(data);
        const requested = data.works.find(
          (work) =>
            work.id === requestedWork || shortId(work.id) === requestedWork,
        );
        setSelectedId(requested?.id ?? data.works[0]?.id ?? null);
      })
      .catch((issue: unknown) => {
        setError(
          issue instanceof Error
            ? issue.message
            : "Search failed. Please try again.",
        );
      })
      .finally(() => setLoading(false));
  }, []);

  const exportProvenance = () => ({
    source: response?.source ?? "Unavailable",
    query,
    retrievedAt: response?.retrievedAt ?? null,
    datasetReleaseId: response?.datasetReleaseId ?? null,
    graphScope: graphScopeLabel,
    filters: describeSearchFilters(searchFilters),
    selectedWorkId: selectedId,
  });

  const downloadExport = (format: string) => {
    if (!visibleWorks.length) {
      setExportNotice("No visible publication records are available to export.");
      return;
    }
    if (visibleWorks.length > MAX_EXPORT_WORKS) {
      setExportNotice(`Export is limited to ${MAX_EXPORT_WORKS} works; this graph has ${visibleWorks.length}. Narrow the graph first.`);
      return;
    }
    const artifact = createExportArtifact(format, visibleWorks as ExportWork[], exportProvenance());
    if (!artifact) {
      setExportNotice(format.startsWith("analytics")
        ? "Analytical exports require an indexed release and a graph within the export limit."
        : `This export exceeds the ${MAX_EXPORT_EDGES.toLocaleString()} edge or 10 MB size limit.`);
      return;
    }
    const file = new Blob([artifact.content], { type: artifact.mimeType });
    const url = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = url;
    link.download = artifact.filename;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setExportNotice(`Downloaded ${artifact.filename}.`);
  };

  const workspaceSnapshot = () => ({
    query,
    response,
    expandedWorks,
    expansionInfo,
    selectedId,
    comparisonIds,
    searchFilters,
    chartMode,
    dark,
    graphLayout: "selected-centered-ring-v1",
    graphNodes: deriveGraphNodeLayout(visibleWorks, selectedId),
    graphNodeIds: visibleWorks.map((work) => work.id),
    graphEdges: visibleWorks.flatMap((work) => work.referencedWorks.filter((id) => visibleWorks.some((candidate) => candidate.id === id)).map((id) => [work.id, id])),
    graphCamera: graphCameraRef.current,
    relationshipTypes: ["citation"],
    timelineState: { chartMode, filters: searchFilters },
    annotations: workspaceLibrary.collections.flatMap((collection) => collection.works.filter((work) => work.note).map((work) => ({ collectionId: collection.id, workId: work.id, note: work.note }))),
    datasetReleaseId: response?.datasetReleaseId ?? null,
    source: response?.source ?? null,
    retrievedAt: response?.retrievedAt ?? null,
  });

  const restoreWorkspace = (workspace: SavedWorkspace) => {
    const snapshot = workspace.snapshot;
    const savedResponse = snapshot.response;
    const savedFilters = snapshot.searchFilters;
    if (
      typeof snapshot.query !== "string" || snapshot.query.length > 240 ||
      !savedResponse || typeof savedResponse !== "object" || Array.isArray(savedResponse) ||
      !Array.isArray((savedResponse as Record<string, unknown>).works) ||
      ((savedResponse as Record<string, unknown>).works as unknown[]).length > MAX_GRAPH_WORKS ||
      !savedFilters || typeof savedFilters !== "object" || Array.isArray(savedFilters)
    ) {
      setWorkspaceMessage("This saved session is invalid or exceeds the restore limits.");
      return;
    }
    const works = (savedResponse as Record<string, unknown>).works as unknown[];
    if (works.some((work) => !work || typeof work !== "object" || typeof (work as Record<string, unknown>).id !== "string" || typeof (work as Record<string, unknown>).title !== "string" || !Array.isArray((work as Record<string, unknown>).referencedWorks))) {
      setWorkspaceMessage("This saved session contains invalid publication records.");
      return;
    }
    const restoredFilters = savedFilters as SearchFilters;
    const filterError = validateSearchFilters(restoredFilters);
    if (filterError) {
      setWorkspaceMessage(`This saved session has invalid search filters: ${filterError}`);
      return;
    }
    setQuery(snapshot.query);
    setResponse(savedResponse as SearchResponse);
    setExpandedWorks(Array.isArray(snapshot.expandedWorks) ? snapshot.expandedWorks as Work[] : []);
    setExpansionInfo(snapshot.expansionInfo && typeof snapshot.expansionInfo === "object" ? snapshot.expansionInfo as Record<string, ExpansionInfo> : {});
    setSelectedId(typeof snapshot.selectedId === "string" ? snapshot.selectedId : null);
    setComparisonIds(Array.isArray(snapshot.comparisonIds) ? snapshot.comparisonIds.filter((id): id is string => typeof id === "string").slice(0, 4) : []);
    setSearchFilters(restoredFilters);
    setChartMode(typeof snapshot.chartMode === "string" ? snapshot.chartMode as ChartMode : "network");
    setDark(snapshot.dark === true);
    setSavedGraphLayout({ selectedId: typeof snapshot.selectedId === "string" ? snapshot.selectedId : null, nodes: snapshot.graphNodes as GraphNodePosition[] });
    const restoredCamera = snapshot.graphCamera as CameraView;
    graphCameraRef.current = restoredCamera;
    setGraphCameraRevision((revision) => revision + 1);
    setError(null);
    setWorkspaceMessage(`Restored “${workspace.name}” from ${workspace.savedAt}.`);
    window.setTimeout(() => setWorkspaceMessage(null), 4000);
  };

  const createCollection = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = newCollectionName.trim();
    if (!name || name.length > 100 || workspaceLibrary.collections.length >= 50) {
      setWorkspaceMessage("Collection names must be 1–100 characters; the local limit is 50 collections.");
      return;
    }
    const tags = [...new Set(newCollectionTags.split(",").map((tag) => tag.trim()).filter(Boolean))];
    if (tags.length > 20 || tags.some((tag) => tag.length > 40)) {
      setWorkspaceMessage("Collections support up to 20 tags, each no longer than 40 characters.");
      return;
    }
    const now = new Date().toISOString();
    const collection: LocalCollection = { id: crypto.randomUUID(), name, tags, createdAt: now, updatedAt: now, works: [] };
    if (!setWorkspaceLibrary((library) => ({ ...library, collections: [...library.collections, collection] }))) return;
    setNewCollectionName("");
    setNewCollectionTags("");
    setWorkspaceMessage(`Created collection “${name}”.`);
  };

  const addWorkToCollection = (collection: LocalCollection) => {
    if (!selected) return;
    if (collection.works.some((work) => work.id === selected.id)) {
      setWorkspaceMessage("This work is already in the collection.");
      return;
    }
    if (collection.works.length >= 500) {
      setWorkspaceMessage("A collection can contain at most 500 works.");
      return;
    }
    const now = new Date().toISOString();
    if (!setWorkspaceLibrary((library) => ({ ...library, collections: library.collections.map((item) => item.id === collection.id ? { ...item, updatedAt: now, works: [...item.works, { id: selected.id, title: selected.title, note: "", sourceId: selected.sourceId ?? null, source: response?.source ?? null, retrievedAt: response?.retrievedAt ?? null, datasetReleaseId: response?.datasetReleaseId ?? null, licenseNote: null }] } : item) }))) return;
    setWorkspaceMessage(`Added “${selected.title}” to “${collection.name}”.`);
  };

  const saveWorkspace = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const name = newWorkspaceName.trim();
    if (!name || name.length > 100) {
      setWorkspaceMessage("Saved session names must be 1–100 characters.");
      return;
    }
    const workspace: SavedWorkspace = { id: crypto.randomUUID(), name, savedAt: new Date().toISOString(), snapshot: workspaceSnapshot() };
    if (!setWorkspaceLibrary((library) => ({ ...library, workspaces: [workspace, ...library.workspaces].slice(0, 50) }))) return;
    setNewWorkspaceName("");
    setWorkspaceMessage(`Saved “${name}”.`);
  };

  const exportWorkspaceLibrary = () => {
    try {
      const data = encodeWorkspaceLibrary(workspaceLibrary);
      const url = URL.createObjectURL(new Blob([data], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = "evidencegraph-workspaces.json";
      link.click();
      URL.revokeObjectURL(url);
      setWorkspaceMessage("Exported collections and saved sessions as JSON.");
    } catch (reason) {
      setWorkspaceMessage(reason instanceof Error ? reason.message : "Workspace export failed.");
    }
  };

  const importWorkspaceFile = async (file?: File) => {
    if (!file) return;
    if (file.size > MAX_WORKSPACE_FILE_BYTES) {
      setWorkspaceMessage("Workspace files are limited to 5 MB.");
      return;
    }
    try {
      const imported = parseWorkspaceLibrary(JSON.parse(await file.text()));
      if (!setWorkspaceLibrary(imported)) return;
      setWorkspaceMessage(`Imported ${imported.collections.length} collections and ${imported.workspaces.length} saved sessions.`);
    } catch (reason) {
      setWorkspaceMessage(reason instanceof Error ? reason.message : "Workspace file could not be imported.");
    }
  };

  const saveTextArtifact = (filename: string, content: string, mimeType: string) => {
    const file = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const visualProvenance = (generatedAt = new Date().toISOString()) => JSON.stringify({
    ...exportProvenance(),
    generatedAt,
    definitions: {
      graphScope: "Only visible records and their displayed relationships are represented.",
      citationDirection: "Citation arrows run from citing work to cited work.",
      providerCitationCount: "Provider-reported cited-by totals are separate from visible graph edge counts.",
    },
    licensing: "Visualization of bibliographic metadata and observed relationships; underlying source licensing terms apply.",
  }, null, 2);

  const downloadVisualProvenance = (provenance: string) => saveTextArtifact(
    "evidencegraph-visualization.provenance.json",
    provenance,
    "application/json;charset=utf-8",
  );

  const inlineSvgMarkup = (svg: SVGSVGElement, provenance: string) => {
    const clone = svg.cloneNode(true) as SVGSVGElement;
    clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
    const box = svg.getBoundingClientRect();
    clone.setAttribute("width", String(Math.max(1, Math.round(box.width))));
    clone.setAttribute("height", String(Math.max(1, Math.round(box.height))));
    const styleProperties = ["fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap", "stroke-linejoin", "opacity", "font-family", "font-size", "font-weight", "text-anchor", "dominant-baseline"];
    const originalNodes = [svg, ...Array.from(svg.querySelectorAll("*"))];
    const cloneNodes = [clone, ...Array.from(clone.querySelectorAll("*"))];
    originalNodes.forEach((node, index) => {
      const computed = window.getComputedStyle(node);
      const inlineStyle = styleProperties.map((property) => `${property}:${computed.getPropertyValue(property)}`).join(";");
      cloneNodes[index]?.setAttribute("style", inlineStyle);
    });
    const metadata = document.createElementNS("http://www.w3.org/2000/svg", "metadata");
    metadata.setAttribute("id", "evidencegraph-provenance");
    metadata.textContent = provenance;
    clone.insertBefore(metadata, clone.firstChild);
    return new XMLSerializer().serializeToString(clone);
  };

  const exportVisualization = (format: "svg" | "png") => {
    const svg = document.querySelector<SVGSVGElement>(".chart-view .chart-canvas svg");
    const graphCanvas = document.querySelector<HTMLCanvasElement>(".graph-wrap canvas");
    const filename = `evidencegraph-visualization.${format}`;
    const provenance = visualProvenance();
    if (document.querySelector(".text-map-canvas")) {
      setExportNotice("Image export is unavailable for the text map because its labels are derived from abstract text. Abstracts remain excluded from exports.");
      return;
    }
    if (format === "svg") {
      if (!svg) {
        setExportNotice("SVG export is unavailable for this view. Select a chart view that renders a vector graphic.");
        return;
      }
      saveTextArtifact(filename, inlineSvgMarkup(svg, provenance), "image/svg+xml;charset=utf-8");
      setExportNotice(`Downloaded ${filename}.`);
      return;
    }
    if (svg) {
      const svgBlob = new Blob([inlineSvgMarkup(svg, provenance)], { type: "image/svg+xml;charset=utf-8" });
      const svgUrl = URL.createObjectURL(svgBlob);
      const image = new Image();
      image.onload = () => {
        const box = svg.getBoundingClientRect();
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(box.width * 2));
        canvas.height = Math.max(1, Math.round(box.height * 2));
        const context = canvas.getContext("2d");
        if (!context) {
          URL.revokeObjectURL(svgUrl);
          setExportNotice("PNG export could not create a canvas for this chart.");
          return;
        }
        context.fillStyle = "#ffffff";
        context.fillRect(0, 0, canvas.width, canvas.height);
        context.scale(2, 2);
        context.drawImage(image, 0, 0, box.width, box.height);
        canvas.toBlob((blob) => {
          URL.revokeObjectURL(svgUrl);
          if (!blob) {
            setExportNotice("PNG export could not encode this chart.");
            return;
          }
          const url = URL.createObjectURL(blob);
          const link = document.createElement("a");
          link.href = url;
          link.download = filename;
          link.click();
          window.setTimeout(() => URL.revokeObjectURL(url), 1000);
          downloadVisualProvenance(provenance);
          setExportNotice(`Downloaded ${filename} and its provenance file.`);
        }, "image/png");
      };
      image.onerror = () => {
        URL.revokeObjectURL(svgUrl);
        setExportNotice("PNG export could not render this vector chart.");
      };
      image.src = svgUrl;
      return;
    }
    if (graphCanvas) {
      graphCanvas.toBlob((blob) => {
        if (!blob) {
          setExportNotice("PNG export is unavailable for this graph canvas.");
          return;
        }
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = filename;
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        downloadVisualProvenance(provenance);
        setExportNotice(`Downloaded ${filename} and its provenance file.`);
      }, "image/png");
      return;
    }
    setExportNotice("PNG export is unavailable because the current view has no exportable graphic.");
  };

  const copyLink = async () => {
    if (!selected) return;
    const params = appendSearchFilters(new URLSearchParams(), searchFilters);
    if (query) params.set("q", query);
    params.set("work", selected.id);
    const link = `${window.location.origin}/?${params.toString()}`;
    try {
      await navigator.clipboard.writeText(link);
      setNotice("Share link copied");
    } catch {
      setNotice(`Clipboard unavailable. Share this URL: ${link}`);
    }
    window.setTimeout(() => setNotice(null), 2600);
  };

  if (profileIdentifier !== null) return <PaperProfile identifier={profileIdentifier} />;
  if (entityIdentifier !== null && entityMatch) {
    return <EntityProfile kind={entityMatch[1] as "author" | "institution" | "topic"} identifier={entityIdentifier} />;
  }

  return (
    <main className={`app-shell ${dark ? "theme-dark" : ""}`}>
      <a className="skip-link" href="#workspace-content">
        Skip to workspace
      </a>
      <aside className="sidebar">
        <a className="brand" href="#top" aria-label="evidencegraph BETA">
          <span className="brand-mark">
            <Network size={19} strokeWidth={1.8} />
          </span>
          <span>
            evidence<span className="brand-light">graph</span>
          </span>{" "}
          <span className="brand-beta">BETA</span>
        </a>
        <div className="sidebar-label">WORKSPACE</div>
        <nav className="side-nav" aria-label="Workspace navigation">
          <a
            className="nav-item active"
            href="#explorer"
            aria-label="Citation explorer"
            aria-current="page"
          >
            <GitBranch size={17} />
            <span>Citation explorer</span>
            <span className="nav-live" />
          </a>
          <a
            className="nav-item"
            href="#results"
            aria-label="Publication search"
          >
            <Search size={17} />
            <span>Publication search</span>
          </a>
          <a className="nav-item" href="#explorer" aria-label="Research charts">
            <BarChart3 size={17} />
            <span>Research charts</span>
          </a>
          <a className="nav-item" href="/observatory.html" aria-label="Corpus observatory">
            <Database size={17} />
            <span>Corpus observatory</span>
          </a>
        </nav>
        <div className="side-divider" />
        <div className="sidebar-label">YOUR LIBRARY</div>
        <div className="library-tools">
          <div className="library-actions">
            <span>{workspaceLibrary.collections.length} collections</span>
            <select aria-label="Sort collections" value={collectionSort} onChange={(event) => setCollectionSort(event.target.value as "updated" | "name" | "tag")}>
              <option value="updated">Recent</option>
              <option value="name">Name</option>
              <option value="tag">Tag</option>
            </select>
          </div>
          <form className="library-form" onSubmit={createCollection}>
            <label htmlFor="new-collection-name">New collection</label>
            <input id="new-collection-name" value={newCollectionName} maxLength={100} onChange={(event) => setNewCollectionName(event.target.value)} placeholder="Collection name" />
            <input aria-label="Collection tags, comma separated" value={newCollectionTags} maxLength={800} onChange={(event) => setNewCollectionTags(event.target.value)} placeholder="Tags (comma separated)" />
            <button type="submit"><Plus size={13} /> Create</button>
          </form>
          <div className="library-list" role="group" aria-label="Collections">
            {[...workspaceLibrary.collections].sort((a, b) => collectionSort === "name" ? a.name.localeCompare(b.name) : collectionSort === "tag" ? (a.tags[0] ?? "￿").localeCompare(b.tags[0] ?? "￿") || a.name.localeCompare(b.name) : b.updatedAt.localeCompare(a.updatedAt)).map((collection) => (
              <details className="library-collection" key={collection.id}>
                <summary><BookOpen size={13} /><span>{collection.name}</span><small>{collection.works.length}</small></summary>
                {collection.tags.length > 0 && <p className="collection-tags">{collection.tags.join(" · ")}</p>}
                <div className="collection-actions">
                  <button type="button" disabled={!selected} onClick={() => addWorkToCollection(collection)}>Add selected work</button>
                  <button type="button" onClick={() => {
                    const name = window.prompt("Rename collection", collection.name)?.trim();
                    if (name && name.length <= 100) setWorkspaceLibrary((library) => ({ ...library, collections: library.collections.map((item) => item.id === collection.id ? { ...item, name, updatedAt: new Date().toISOString() } : item) }));
                  }}>Rename</button>
                  <button type="button" onClick={() => {
                    const raw = window.prompt("Edit tags (comma separated)", collection.tags.join(", "));
                    if (raw !== null) {
                      const tags = [...new Set(raw.split(",").map((tag) => tag.trim()).filter(Boolean))];
                      if (tags.length > 20 || tags.some((tag) => tag.length > 40)) setWorkspaceMessage("Collections support up to 20 tags, each no longer than 40 characters.");
                      else setWorkspaceLibrary((library) => ({ ...library, collections: library.collections.map((item) => item.id === collection.id ? { ...item, tags, updatedAt: new Date().toISOString() } : item) }));
                    }
                  }}>Tags</button>
                  <button type="button" onClick={() => {
                    if (window.confirm(`Delete “${collection.name}” and its personal notes?`)) setWorkspaceLibrary((library) => ({ ...library, collections: library.collections.filter((item) => item.id !== collection.id) }));
                  }} aria-label={`Delete ${collection.name}`}><Trash2 size={13} /></button>
                </div>
                {collection.works.length === 0 ? <small className="collection-empty">No saved works yet.</small> : collection.works.map((work) => (
                  <div className="collection-work" key={work.id}>
                    <span title={work.id}>{work.title}</span>
                    <textarea aria-label={`Personal note for ${work.title}`} maxLength={5000} placeholder="Personal note" value={work.note} onChange={(event) => setWorkspaceLibrary((library) => ({ ...library, collections: library.collections.map((item) => item.id === collection.id ? { ...item, updatedAt: new Date().toISOString(), works: item.works.map((entry) => entry.id === work.id ? { ...entry, note: event.target.value } : entry) } : item) }))} />
                    <button type="button" onClick={() => setWorkspaceLibrary((library) => ({ ...library, collections: library.collections.map((item) => item.id === collection.id ? { ...item, updatedAt: new Date().toISOString(), works: item.works.filter((entry) => entry.id !== work.id) } : item) }))}>Remove work</button>
                  </div>
                ))}
              </details>
            ))}
          </div>
          <details className="saved-sessions">
            <summary>Saved sessions <small>{workspaceLibrary.workspaces.length}</small></summary>
            <form className="library-form" onSubmit={saveWorkspace}>
              <label htmlFor="new-session-name">Save current research view</label>
              <input id="new-session-name" value={newWorkspaceName} maxLength={100} onChange={(event) => setNewWorkspaceName(event.target.value)} placeholder="Session name" />
              <button type="submit" disabled={!response}><Plus size={13} /> Save session</button>
            </form>
            {workspaceLibrary.workspaces.map((workspace) => (
              <div className="saved-session-item" key={workspace.id}>
                <button type="button" onClick={() => restoreWorkspace(workspace)}>{workspace.name}<small>{new Date(workspace.savedAt).toLocaleDateString()}</small></button>
                <button type="button" aria-label={`Delete ${workspace.name}`} onClick={() => setWorkspaceLibrary((library) => ({ ...library, workspaces: library.workspaces.filter((item) => item.id !== workspace.id) }))}><Trash2 size={13} /></button>
              </div>
            ))}
            {workspaceLibrary.workspaces.length === 0 && <small className="collection-empty">No saved sessions yet.</small>}
          </details>
          <div className="workspace-file-actions">
            <button type="button" onClick={exportWorkspaceLibrary}>Export workspace JSON</button>
            <button type="button" onClick={() => workspaceFileInput.current?.click()}><Upload size={13} /> Import workspace JSON</button>
            <input ref={workspaceFileInput} type="file" accept="application/json,.json" aria-label="Import workspace JSON file" hidden onChange={(event) => { void importWorkspaceFile(event.target.files?.[0]); event.currentTarget.value = ""; }} />
          </div>
          <p className="workspace-storage-note">Saved only in this browser. Sessions preserve their source and release metadata.</p>
          {workspaceMessage && <p className="workspace-message" role="status">{workspaceMessage}</p>}
        </div>
        <div className="sidebar-bottom">
          <div className="release-card">
            <div className="release-head">
              <span className="release-dot" />
              <span>
                {response?.datasetReleaseId ? "INDEXED RELEASE" : "LIVE SOURCE"}
              </span>
            </div>
            <strong>
              {response?.datasetReleaseId
                ? "EvidenceGraph release"
                : "OpenAlex Works"}
            </strong>
            <small>
              {response?.datasetReleaseId ??
                "On-demand search · no local release"}
            </small>
            <a href="https://openalex.org" target="_blank" rel="noreferrer">
              About the index <ExternalLink size={12} />
            </a>
          </div>
          <button
            className="help-link"
            type="button"
            aria-label="About the evidence"
            onClick={() =>
              setNotice(
                "EvidenceGraph keeps citation links distinct from semantic similarity. Citation counts come from the provider and are not measures of research quality.",
              )
            }
          >
            <CircleHelp size={16} />
            <span>About the evidence</span>
          </button>
        </div>
      </aside>

      <section className="main-column" id="top">
        <header className="topbar">
          <div className="breadcrumb">
            <span>Workspace</span>
            <span className="crumb-slash">/</span>
            <strong>Citation explorer</strong>
          </div>
          <div className="top-actions">
            <a className="atlas-nav-link" href="/atlas">Semantic atlas</a>
            <div className="source-status">
              <span className="status-pulse" />
              OpenAlex source
            </div>
            <button
              className="theme-toggle"
              aria-label={`Switch to ${dark ? "light" : "dark"} theme`}
              title={`Switch to ${dark ? "light" : "dark"} theme`}
              onClick={() => setDark(!dark)}
            >
              {dark ? <Sun size={15} /> : <Moon size={15} />}
            </button>
          </div>
        </header>
        <div className="workspace-content" id="workspace-content" tabIndex={-1}>
          <div className="page-heading">
            <div>
              <div className="eyebrow">
                <Compass size={13} /> RESEARCH WORKSPACE <span>·</span>{" "}
                <span className="eyebrow-muted">LIVE PROVIDER SEARCH</span>
              </div>
              <h1>Follow the evidence.</h1>
              <p>Explore the connections behind scientific knowledge.</p>
            </div>
            <div className="export-control">
              <details className="export-menu">
                <summary className="export-button" aria-label="Export results">
                  <FileDown size={15} /> Export results <ChevronDown size={13} />
                </summary>
                <div className="export-menu-content">
                  <p className="export-scope-note">{visibleWorks.length} visible works · {exportEdgeCount > MAX_EXPORT_EDGES ? `more than ${MAX_EXPORT_EDGES.toLocaleString()}` : exportEdgeCount} in-scope edges</p>
                  <p className="export-scope-note">Exports include provenance and licensing notes. Abstracts and full text are excluded. Limits: {MAX_EXPORT_WORKS} works, {MAX_EXPORT_EDGES.toLocaleString()} edges, 10 MB.</p>
                  <h3>Bibliographic</h3>
                  <button type="button" onClick={() => downloadExport("bibtex")}>BibTeX</button>
                  <button type="button" onClick={() => downloadExport("ris")}>RIS</button>
                  <button type="button" onClick={() => downloadExport("csl-json")}>CSL-JSON</button>
                  <h3>Graph data</h3>
                  <button type="button" onClick={() => downloadExport("graph-json")}>Graph JSON</button>
                  <button type="button" onClick={() => downloadExport("graphml")}>GraphML</button>
                  <button type="button" onClick={() => downloadExport("gexf")}>GEXF</button>
                  <button type="button" onClick={() => downloadExport("nodes-csv")}>Node CSV</button>
                  <button type="button" onClick={() => downloadExport("edges-csv")}>Edge CSV</button>
                  <h3>Analytics and visuals</h3>
                  <button type="button" disabled={!response?.datasetReleaseId} title={!response?.datasetReleaseId ? "Requires an indexed dataset release" : undefined} onClick={() => downloadExport("analytics-json")}>Analytics JSON</button>
                  <button type="button" disabled={!response?.datasetReleaseId} title={!response?.datasetReleaseId ? "Requires an indexed dataset release" : undefined} onClick={() => downloadExport("analytics-csv")}>Analytics CSV</button>
                  <button type="button" disabled title="Parquet output is unavailable in this browser build">Analytics Parquet unavailable</button>
                  <button type="button" onClick={() => void exportVisualization("svg")}>Current visualization SVG</button>
                  <button type="button" onClick={() => void exportVisualization("png")}>Current visualization PNG</button>
                  <p className="export-scope-note">Analytics exports require an indexed release. Parquet output is unavailable in this browser build. Visual export reports when the current view has no compatible graphic.</p>
                  {exportNotice ? <p className="export-status" role="status">{exportNotice}</p> : null}
                </div>
              </details>
            </div>
          </div>

          <section
            className="search-block"
            aria-label="Search scientific publications"
          >
            <div
              className={`search-field ${error && !response ? "field-error" : ""}`}
            >
              <Search size={19} />
              <input
                ref={input}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => event.key === "Enter" && void runSearch()}
                placeholder="Search papers, topics, authors, or DOI…"
                aria-label="Search papers, topics, authors, or DOI"
                aria-invalid={Boolean(error && query.trim().length < 2)}
                aria-describedby={error ? "search-error" : undefined}
              />
              <span className="keyboard-hint">
                <Command size={11} /> K
              </span>
              <button
                type="button"
                className="search-submit"
                onClick={() => void runSearch()}
                disabled={loading}
              >
                {loading ? (
                  <LoaderCircle className="spin" size={17} />
                ) : (
                  <>
                    Explore <ArrowUpRight size={15} />
                  </>
                )}
              </button>
            </div>
            <label className="search-mode-control">
              Retrieval mode
              <select
                value={searchFilters.retrievalMode}
                onChange={(event) => {
                  const next = {
                    ...searchFilters,
                    retrievalMode: event.target.value as SearchFilters["retrievalMode"],
                    page: 1,
                  };
                  setSearchFilters(next);
                  if (query.trim().length >= 2) void runSearch(query, 1, next);
                  else writeSearchUrl(query, next);
                }}
              >
                <option value="keyword">Keyword</option>
                <option value="semantic">Semantic (exact)</option>
                <option value="hybrid">Hybrid</option>
              </select>
            </label>
            <div className="search-under">
              <span>Try a topic</span>
              {suggestions.map((suggestion) => (
                <button
                  key={suggestion}
                  onClick={() => void runSearch(suggestion)}
                >
                  {suggestion}
                  <ArrowUpRight size={11} />
                </button>
              ))}
            </div>
            {error && (
              <div className="inline-error" role="alert">
                <span id="search-error">{error}</span>
                {(query.trim().length >= 2 || searchFilters.identifier.length > 0) && (
                  <button
                    type="button"
                    onClick={() => void runSearch()}
                    disabled={loading}
                  >
                    Try again
                  </button>
                )}
              </div>
            )}
          </section>

          <div className="workspace-grid" id="explorer">
            <section className="panel graph-panel">
              <div className="panel-head">
                <div>
                  <div className="panel-kicker">
                    <span className="tiny-green-dot" /> DATA VIEWS
                  </div>
                  <h2>Research visualizations</h2>
                </div>
                <span className="graph-scope">
                  {visibleWorks.length} visible
                </span>
              </div>
              <ResearchCharts
                works={visibleWorks}
                selectedId={selectedId}
                onSelect={setSelectedId}
                scopeLabel={graphScopeLabel}
                comparisonWorks={response?.works ?? []}
                comparisonGraphWorks={visibleWorks}
                comparisonIds={comparisonIds}
                onComparisonIdsChange={setComparisonIds}
                query={query}
                source={response?.source ?? "Unavailable"}
                retrievedAt={response?.retrievedAt ?? null}
                datasetReleaseId={response?.datasetReleaseId ?? null}
                filters={describeSearchFilters(searchFilters)}
                mode={chartMode}
                onModeChange={setChartMode}
                renderNetwork={() => (
                  <>
                    <div className="graph-wrap">
                      <GraphCanvas
                        works={visibleWorks}
                        selectedId={selectedId}
                        onSelect={setSelectedId}
                        dark={dark}
                        cameraState={graphCameraRef.current}
                        onCameraStateChange={onGraphCameraChange}
                        savedLayout={savedGraphLayout}
                      />
                      {response && (
                        <div className="graph-counter">
                          <span>{visibleWorks.length} papers</span>
                          <i /> <span>{citationEdges} observed links</span>
                        </div>
                      )}
                    </div>
                    <div className="graph-legend">
                      <span>
                        <i className="legend-node selected" />
                        Selected work
                      </span>
                      <span>
                        <i className="legend-node" />
                        Loaded work
                      </span>
                      <span>
                        <i className="legend-edge" />
                        Observed citation
                      </span>
                      <button
                        type="button"
                        onClick={() =>
                          setNotice(
                            "Directed links come from OpenAlex reference records among loaded works. Missing links do not establish that no citation exists.",
                          )
                        }
                      >
                        <CircleHelp size={13} />
                        How to read
                      </button>
                    </div>
                    <div className="graph-note" id="graph-note">
                      <span className="note-bar" />
                      <p>
                        {response
                          ? `${citationEdges} directed citation links connect ${visibleWorks.length} visible works.`
                          : "Citation edges appear when OpenAlex reports references between loaded works."}{" "}
                        Use the publication list to select works with a
                        keyboard.{" "}
                        <button
                          type="button"
                          onClick={() =>
                            setNotice(
                              "Provider-reported citation counts and observed graph edges describe index coverage. They do not measure correctness, quality, or importance.",
                            )
                          }
                        >
                          Evidence limits
                        </button>
                      </p>
                    </div>
                  </>
                )}
              />
              <WorkDataTable
                works={visibleWorks}
                selectedId={selectedId}
                onSelect={setSelectedId}
                label="View citation graph works and links as a table"
              />
            </section>

            <aside
              className="panel inspector-panel"
              aria-label="Work inspector"
            >
              <div className="inspector-top">
                <div className="panel-kicker">WORK INSPECTOR</div>
                {selected && selectedIsSearchResult && (
                  <button
                    className="share-button"
                    onClick={() => void copyLink()}
                  >
                    <ExternalLink size={13} />
                    Share
                  </button>
                )}
              </div>
              {selected ? (
                <>
                  <div className="work-tags">
                    <span className="tag-type">
                      {selected.type?.replaceAll("_", " ") ?? "Work"}
                    </span>
                    {selected.openAccess === true && (
                      <span className="tag-open">OPEN ACCESS</span>
                    )}
                    {selected.retracted === true && (
                      <span className="tag-retracted">RETRACTED</span>
                    )}
                  </div>
                  <h2 className="work-title">{selected.title}</h2>
                  <div className="work-meta">
                    {selected.year ?? "Year unavailable"}
                    {selected.venue ? (
                      <>
                        <span>·</span>
                        {selected.venue}
                      </>
                    ) : null}
                  </div>
                  <p className="work-authors">
                    {selected.authorEntities?.length
                      ? selected.authorEntities.slice(0, 4).map((author, index) => (
                          <span key={`${author.id ?? author.name}-${index}`}>
                            {index > 0 ? ", " : ""}
                            {author.id ? (
                              <a href={`/author/${encodeURIComponent(author.id)}`}>{author.name}</a>
                            ) : author.name}
                          </span>
                        ))
                      : selected.authors.slice(0, 4).join(", ")}
                    {selected.authors.length > 4
                      ? ` +${selected.authors.length - 4}`
                      : ""}
                  </p>
                  {selected.topicEntities?.length ? (
                    <div className="entity-chip-list" aria-label="Topic profiles">
                      {selected.topicEntities.map((topic) => (
                        <a key={topic.id} href={`/topic/${encodeURIComponent(topic.id)}`}>{topic.name}</a>
                      ))}
                    </div>
                  ) : null}
                  {selected.institutionEntities?.length ? (
                    <div className="entity-chip-list" aria-label="Institution profiles">
                      {selected.institutionEntities.map((institution) => (
                        <a key={institution.id} href={`/institution/${encodeURIComponent(institution.id)}`}>{institution.name}</a>
                      ))}
                    </div>
                  ) : null}
                  <a className="profile-open-link" href={`/paper/${encodeURIComponent(selected.id)}`}>
                    Open publication profile
                  </a>
                  <div className="citation-stat">
                    <div className="citation-stat-icon">
                      <ArrowDownLeft size={16} />
                    </div>
                    <div>
                      <strong>
                        {selected.providerCitedByCount?.toLocaleString() ?? "—"}
                        {selected.providerCitedByCount === null && (
                          <span className="visually-hidden">
                            Provider-reported citation count unavailable
                          </span>
                        )}
                      </strong>
                      <span>Provider-reported citations</span>
                    </div>
                    <button
                      type="button"
                      aria-label="Explain provider-reported citation count"
                      title="Provider count is not the number of citation edges displayed here"
                      onClick={() =>
                        setNotice(
                          "This total is reported by OpenAlex. It may include citing works outside the current results and does not indicate scientific reliability.",
                        )
                      }
                    >
                      <CircleHelp size={14} />
                    </button>
                  </div>
                  <div className="abstract-block">
                    <div className="detail-label">
                      ABSTRACT{" "}
                      {selected.abstract && (
                        <button onClick={() => setShowAbstract(!showAbstract)}>
                          {showAbstract ? "Collapse" : "Read more"}
                          <ChevronDown
                            size={13}
                            className={showAbstract ? "rotate" : ""}
                          />
                        </button>
                      )}
                    </div>
                    {selected.abstract ? (
                      <p
                        className={
                          showAbstract
                            ? "abstract-text expanded"
                            : "abstract-text"
                        }
                      >
                        {selected.abstract}
                      </p>
                    ) : (
                      <p className="abstract-unavailable">
                        No abstract was returned by{" "}
                        {response?.source ?? "the active source"} for this work.
                      </p>
                    )}
                  </div>
                  <section
                    className="network-expansion"
                    aria-label="Expand citation network"
                  >
                    <div className="detail-label">EXPAND CITATION NETWORK</div>
                    {graphWorks.length >= MAX_GRAPH_WORKS ? (
                      <p role="status">
                        This search graph reached the {MAX_GRAPH_WORKS}-work limit.
                        Further neighborhood expansion is stopped for this search.
                      </p>
                    ) : null}
                    <div className="expansion-actions">
                      {(["references", "citations"] as const).map(
                        (direction) => {
                          const key = `${selected.id}:${direction}`;
                          const info = expansionInfo[key];
                          const indexedPaging =
                            info?.selectionStrategy === "work_id_ascending" &&
                            info.nextCursor !== undefined;
                          const hasMore =
                            !info ||
                            (indexedPaging
                              ? Boolean(info.nextCursor)
                              : info.nextOffset < info.total &&
                                info.nextOffset < 200);
                          const capReached = Boolean(
                            info && !indexedPaging && info.total > 200 && info.nextOffset >= 200,
                          );
                          const referenceCount =
                            direction === "references"
                              ? selected.referencedWorks.length
                              : null;
                          const relationshipLookupUnavailable =
                            !selected.sourceId &&
                            !response?.source.toLowerCase().includes("indexed");
                          return (
                            <div className="expansion-action" key={direction}>
                              <button
                                type="button"
                                disabled={
                                  expanding !== null ||
                                  graphWorks.length >= MAX_GRAPH_WORKS ||
                                  relationshipLookupUnavailable ||
                                  (direction === "references" &&
                                    referenceCount === 0) ||
                                  !hasMore
                                }
                                onClick={() =>
                                  void expandRelationships(direction)
                                }
                              >
                                {expanding === key ? (
                                  <LoaderCircle className="spin" size={13} />
                                ) : null}
                                {info
                                  ? graphWorks.length >= MAX_GRAPH_WORKS
                                    ? `Graph limit reached · ${MAX_GRAPH_WORKS} works`
                                    : capReached
                                      ? `Offset limit reached · ${info.loaded} returned`
                                      : `${hasMore ? "Load more" : "Loaded"} ${direction === "references" ? "references" : "citing works"} · ${info.loaded} of ${info.total}`
                                  : direction === "references"
                                    ? graphWorks.length >= MAX_GRAPH_WORKS
                                      ? `Graph limit reached · ${MAX_GRAPH_WORKS} works`
                                      : `Expand references · ${referenceCount} reported`
                                    : graphWorks.length >= MAX_GRAPH_WORKS
                                      ? `Graph limit reached · ${MAX_GRAPH_WORKS} works`
                                      : "Expand citing works"}
                              </button>
                              {expanding === key ? (
                                <button
                                  type="button"
                                  aria-label="Cancel relationship expansion"
                                  onClick={() => relationshipExpansionController.current?.abort()}
                                >
                                  Cancel
                                </button>
                              ) : null}
                              {info?.availableCount !== undefined &&
                              info.returnedCount !== undefined &&
                              info.selectionStrategy === "work_id_ascending" ? (
                                <p>
                                  Indexed page: {info.returnedCount} work
                                  {info.returnedCount === 1 ? "" : "s"} returned
                                  from {info.availableCount} available
                                  relationships. Selection order: ascending work ID.
                                </p>
                              ) : null}
                              {!relationshipLookupUnavailable &&
                                direction === "references" &&
                                selected.referencedWorks.length === 0 && (
                                  <p>
                                    {response?.source ?? "The active source"}{" "}
                                    returned no reference IDs for this work.
                                    Missing reference data does not establish
                                    that no references exist.
                                  </p>
                                )}
                              {info?.total === 0 && (
                                <p>
                                  {info.source.toLowerCase().includes("indexed")
                                    ? `No ${direction === "references" ? "references" : "citing works"} were found in this indexed release. Relationships outside the release are not represented.`
                                    : `${info.source} returned no ${direction === "references" ? "referenced works" : "citing works"} for this work; provider coverage may be incomplete.`}
                                </p>
                              )}
                              {info &&
                                !indexedPaging &&
                                info.total > 200 &&
                                info.nextOffset >= 200 && (
                                  <p>
                                    Pagination stopped at the 200 offset limit.
                                    This page can return up to 24 records, and
                                    additional relationships may exist.
                                  </p>
                                )}
                              {info &&
                                info.nextOffset >= info.total &&
                                info.loaded < info.total &&
                                !(
                                  info.total > 200 && info.nextOffset >= 200
                                ) && (
                                  <p>
                                    The source reports {info.total}{" "}
                                    relationships, but returned {info.loaded}{" "}
                                    work records. Missing records may reflect
                                    source coverage and do not establish that
                                    relationships are absent.
                                  </p>
                                )}
                            </div>
                          );
                        },
                      )}
                    </div>
                    {expansionError && expansionErrorDirection ? (
                      <div className="expansion-error" role="alert">
                        <span>{expansionError}</span>
                        <button
                          type="button"
                          onClick={() =>
                            void expandRelationships(expansionErrorDirection)
                          }
                        >
                          Retry
                        </button>
                      </div>
                    ) : (
                      <>
                        {!selected.sourceId &&
                          !response?.source
                            .toLowerCase()
                            .includes("indexed") && (
                            <p>
                              This result has no provider work ID, so citation
                              relationships cannot be requested for it.
                            </p>
                          )}
                        <p>
                          Loads up to 24 work records per step. Provider totals
                          are not graph edges until records are returned;
                          missing records can reflect source coverage.
                        </p>
                      </>
                    )}
                  </section>
                  <section className="citation-context-inspector" aria-label="Citation context inspector">
                    <div className="detail-label">PROVIDER-SUPPLIED CITATION CONTEXTS</div>
                    <p className="context-explanation">Passages and intent labels are source observations. Intent does not establish agreement or correctness. No displayed passage does not mean the citation is absent.</p>
                    <div className="expansion-actions" role="group" aria-label="Citation context direction">
                      {(["references", "citations"] as const).map((direction) => (
                        <button key={direction} type="button" aria-pressed={contextDirection === direction}
                          onClick={() => setContextDirection(direction)}>
                          {direction === "references" ? "Contexts in this work's references" : "Contexts in works citing this one"}
                        </button>
                      ))}
                    </div>
                    {!citationContextResponse && !citationContextsErrorMessage ? <p role="status">Loading permitted citation contexts…</p> : null}
                    {citationContextsErrorMessage ? <p className="expansion-error" role="alert">{citationContextsErrorMessage}</p> : null}
                    {citationContextResponse?.source === "unavailable" ? <p className="profile-empty">Provider-supplied contexts are unavailable for this source. Citation relationships are shown separately.</p> : null}
                    {citationContextResponse?.source === "EvidenceGraph indexed release" && citationContextResponse.contexts.length === 0 ? <p className="profile-empty">No display-permitted context passages are indexed for this direction. This does not establish that no citation relationships exist.</p> : null}
                    {citationContextResponse?.contexts.map((context, index) => {
                      const neighborId = contextDirection === "references" ? context.cited_work_id : context.citing_work_id;
                      const neighbor = graphWorks.find((work) => work.id === neighborId);
                      return (
                        <article className="citation-context-card" key={`${context.provider}:${context.source_release}:${context.citing_work_id}:${context.cited_work_id}:${index}`}>
                          <p className="context-edge-label">{contextDirection === "references" ? "Citing work" : "Cited work"}: {selected.title}</p>
                          <p className="context-edge-label">{contextDirection === "references" ? "Cited work" : "Citing work"}: {neighbor ? <button type="button" onClick={() => setSelectedId(neighborId)}>{neighbor.title}</button> : neighborId}</p>
                          {context.context_text ? <blockquote>{context.context_text}</blockquote> : <p className="profile-empty">The provider supplied citation metadata without a context passage.</p>}
                          <dl>
                            <div><dt>Provider</dt><dd>{context.provider}</dd></div>
                            <div><dt>Intent label</dt><dd>{context.citation_intent ?? "Not supplied"}</dd></div>
                            <div><dt>Influential indicator</dt><dd>{context.influential === null ? "Not supplied" : context.influential ? "Marked influential by provider" : "Not marked influential by provider"}</dd></div>
                            <div><dt>Source record</dt><dd>{context.source_record_id ?? "Unavailable"}</dd></div>
                            <div><dt>Source release</dt><dd>{context.source_release ?? "Unavailable"}</dd></div>
                            <div><dt>Retrieved</dt><dd>{new Date(context.retrieved_at).toLocaleString()}</dd></div>
                            <div><dt>Rights note</dt><dd>{context.license_note ?? "Unavailable"}</dd></div>
                          </dl>
                        </article>
                      );
                    })}
                    {citationContextResponse?.source === "EvidenceGraph indexed release" && citationContextResponse.contexts.length < citationContextResponse.total ? (
                      <button type="button" disabled={citationContextsMoreLoading} onClick={() => void loadMoreCitationContexts()}>
                        {citationContextsMoreLoading ? "Loading…" : `Load more contexts · ${citationContextResponse.contexts.length} of ${citationContextResponse.total}`}
                      </button>
                    ) : null}
                  </section>
                  <div className="connected-block">
                    <div className="detail-label">
                      LINKED IN THIS GRAPH <span>{linkedPapers.length}</span>
                    </div>
                    {linkedPapers.length ? (
                      <div className="linked-list">
                        {linkedPapers.slice(0, 4).map((paper) => (
                          <button
                            key={paper.id}
                            onClick={() => setSelectedId(paper.id)}
                          >
                            <span className="linked-line">
                              <i />
                              {selected.referencedWorks.includes(paper.id)
                                ? "References"
                                : "Cited by"}
                            </span>
                            <strong>{paper.title}</strong>
                            <small>{paper.year ?? "Year unavailable"}</small>
                          </button>
                        ))}
                      </div>
                    ) : (
                      <p className="no-links">
                        No citation links to other visible results. The broader
                        index may contain additional relationships.
                      </p>
                    )}
                  </div>
                  <div className="inspector-footer">
                    {doiUrl(selected.doi) ||
                    openAlexSourceUrl(selected.sourceId) ? (
                      <a
                        href={
                          doiUrl(selected.doi) ??
                          openAlexSourceUrl(selected.sourceId)!
                        }
                        target="_blank"
                        rel="noreferrer"
                      >
                        Open source record <ExternalLink size={13} />
                      </a>
                    ) : (
                      <span className="source-record-unavailable">
                        Source record link unavailable
                      </span>
                    )}
                    <span>{shortId(selected.id)}</span>
                  </div>
                </>
              ) : (
                <div className="inspector-empty">
                  <div className="inspector-empty-icon">
                    <BookOpen size={19} />
                  </div>
                  <strong>Select a publication</strong>
                  <p>
                    Choose a search result or graph node to inspect its
                    metadata, abstract, and observed citation links.
                  </p>
                </div>
              )}
            </aside>
          </div>

          <section
            className="panel results-panel"
            id="results"
            aria-busy={loading}
          >
            <div className="results-header">
              <div>
                <div className="panel-kicker">PUBLICATIONS</div>
                <h2>
                  {response
                    ? `Results for “${query}”`
                    : "Start with a question"}
                </h2>
              </div>
              <div className="results-actions">
                {response ? <span>{response.total === null ? "Total unknown" : `${response.total.toLocaleString()} ${response.source} matches`}</span> : null}
                <button
                  type="button"
                  aria-expanded={showFilters}
                  onClick={() => setShowFilters(!showFilters)}
                >
                  <Filter size={14} />
                  {showFilters ? "Hide result filters" : "Show result filters"}{hasSearchFilters(searchFilters) ? " · active" : ""}
                </button>
              </div>
            </div>
            {showFilters && (
              <div className="publication-filter-panel" aria-label="Publication search filters">
                <div className="publication-filter-grid">
                  <label>DOI exact lookup<input value={searchFilters.identifier} onChange={(event) => setSearchFilters({ ...searchFilters, identifier: event.target.value })} placeholder="10.xxxx/example" /></label>
                  <label>Author OpenAlex ID<input value={searchFilters.authorId} onChange={(event) => setSearchFilters({ ...searchFilters, authorId: event.target.value })} placeholder="A123…" /></label>
                  <label>Venue OpenAlex ID<input value={searchFilters.venueId} onChange={(event) => setSearchFilters({ ...searchFilters, venueId: event.target.value })} placeholder="S123…" /></label>
                  <label>Institution OpenAlex ID<input value={searchFilters.institutionId} onChange={(event) => setSearchFilters({ ...searchFilters, institutionId: event.target.value })} placeholder="I123…" /></label>
                  <label>Topic OpenAlex ID<input value={searchFilters.topicId} onChange={(event) => setSearchFilters({ ...searchFilters, topicId: event.target.value })} placeholder="T123…" /></label>
                  <label>Language code<input value={searchFilters.language} onChange={(event) => setSearchFilters({ ...searchFilters, language: event.target.value })} placeholder="en" maxLength={3} /></label>
                  <label>Publication type<input value={searchFilters.publicationType} onChange={(event) => setSearchFilters({ ...searchFilters, publicationType: event.target.value })} placeholder="article" /></label>
                  <label>From year<input type="number" min="1600" max={new Date().getFullYear()} value={searchFilters.fromDate ? searchFilters.fromDate.slice(0, 4) : ""} onChange={(event) => setSearchFilters({ ...searchFilters, fromDate: event.target.value ? `${event.target.value}-01-01` : "" })} placeholder="Any" /></label>
                  <label>Published from date<input type="date" value={searchFilters.fromDate} onChange={(event) => setSearchFilters({ ...searchFilters, fromDate: event.target.value })} /></label>
                  <label>Published through<input type="date" value={searchFilters.toDate} onChange={(event) => setSearchFilters({ ...searchFilters, toDate: event.target.value })} /></label>
                  <label>Minimum citations<input type="number" min="0" max="2000000000" value={searchFilters.minCitations} onChange={(event) => setSearchFilters({ ...searchFilters, minCitations: event.target.value })} placeholder="Any" /></label>
                  <label>Maximum citations<input type="number" min="0" max="2000000000" value={searchFilters.maxCitations} onChange={(event) => setSearchFilters({ ...searchFilters, maxCitations: event.target.value })} placeholder="Any" /></label>
                  <label>Open access<select value={searchFilters.openAccess} onChange={(event) => setSearchFilters({ ...searchFilters, openAccess: event.target.value as SearchFilters["openAccess"] })}><option value="any">Any / unavailable</option><option value="true">Open access</option><option value="false">Not open access</option></select></label>
                  <label>Abstract<select value={searchFilters.abstract} onChange={(event) => setSearchFilters({ ...searchFilters, abstract: event.target.value as SearchFilters["abstract"] })}><option value="any">Any / unavailable</option><option value="true">Available</option><option value="false">Unavailable</option></select></label>
                  <label>Full text<select value={searchFilters.fullText} onChange={(event) => setSearchFilters({ ...searchFilters, fullText: event.target.value as SearchFilters["fullText"] })}><option value="any">Any / unavailable</option><option value="true">Available</option><option value="false">Unavailable</option></select></label>
                  <label>Retraction status<select value={searchFilters.retracted} onChange={(event) => setSearchFilters({ ...searchFilters, retracted: event.target.value as SearchFilters["retracted"] })}><option value="any">Any / unavailable</option><option value="true">Marked retracted</option><option value="false">Not marked retracted</option></select></label>
                  <label>Embedding availability<select disabled value="unavailable"><option value="unavailable">Unavailable from this source</option></select></label>
                  <label>Source coverage<select disabled value="unavailable"><option value="unavailable">Unavailable from this source</option></select></label>
                </div>
                <p className="filter-availability-note">Embedding and source-coverage filters are not provided by this search source. They are shown as unavailable, not as zero or no coverage.</p>
                <div className="publication-filter-actions">
                  <span>{response ? `${visibleWorks.length} of ${graphWorks.length} returned works` : "Filters will be validated before search."}</span>
                  <button type="button" className="clear-filters" onClick={() => setSearchFilters({ ...defaultSearchFilters, view: searchFilters.view })}>Clear filters</button>
                  <button type="button" className="apply-filters" disabled={loading} onClick={() => void runSearch(query, 1, { ...searchFilters, page: 1 })}>Apply filters</button>
                </div>
              </div>
            )}
            {response && !loading && pageWorks.length ? (
              <div className="search-results-toolbar" aria-label="Search result controls">
                <label>Sort by<select value={searchFilters.sort} onChange={(event) => void runSearch(query, 1, { ...searchFilters, sort: event.target.value as SearchFilters["sort"], page: 1 })}><option value="relevance">Relevance</option><option value="date">Publication date</option><option value="citations">Citation count</option><option value="title">Title within page</option></select></label>
                <button type="button" onClick={() => void runSearch(query, 1, { ...searchFilters, sortDirection: searchFilters.sortDirection === "desc" ? "asc" : "desc", page: 1 })}>{searchFilters.sortDirection === "desc" ? "Descending" : "Ascending"}</button>
                <div className="search-view-toggle" role="group" aria-label="Search results layout">
                  <button type="button" aria-pressed={searchFilters.view === "list"} onClick={() => { const next = { ...searchFilters, view: "list" as const }; setSearchFilters(next); writeSearchUrl(query, next); }}>List</button>
                  <button type="button" aria-pressed={searchFilters.view === "table"} onClick={() => { const next = { ...searchFilters, view: "table" as const }; setSearchFilters(next); writeSearchUrl(query, next); }}>Compact table</button>
                </div>
              </div>
            ) : null}
            {response && !loading && pageWorks.length > 0 && response.total !== null && response.total > ((searchFilters.page - 1) * (response.perPage ?? 24) + pageWorks.length) && pageWorks.length < (response.perPage ?? 24) ? (
              <p className="search-coverage-notice" role="status">The provider reports additional matching records beyond those returned on this page. Some results may be unavailable in the current source response.</p>
            ) : null}
            {response && !loading && response.retrieval ? (
              <div className="search-retrieval-status" role="status">
                <p><strong>Retrieval: {response.retrieval.usedMode}</strong> · {response.retrieval.method}</p>
                {response.retrieval.reason ? <p>{response.retrieval.reason}</p> : null}
                {response.retrieval.evaluation ? <p>Approximate candidate recall@{response.retrieval.evaluation.k}: {(response.retrieval.evaluation.value * 100).toFixed(1)}% (measured against exact neighbors for this query).</p> : null}
                {response.rankingEvidence?.length ? (
                  <details>
                    <summary>Ranking evidence for returned works</summary>
                    <ul>
                      {response.rankingEvidence.slice(0, 8).map((evidence) => (
                        <li key={evidence.workId}>
                          {shortId(evidence.workId)}: {evidence.keywordRank ? `keyword rank ${evidence.keywordRank}` : "no keyword match"}
                          {evidence.semanticRank ? ` · semantic rank ${evidence.semanticRank}` : ""}
                          {evidence.keywordScore !== undefined ? ` · keyword score ${evidence.keywordScore.toFixed(4)}` : ""}
                          {evidence.cosineSimilarity !== undefined ? ` · cosine ${evidence.cosineSimilarity.toFixed(4)}` : ""}
                          {evidence.rrfScore !== undefined ? ` · RRF ${evidence.rrfScore.toFixed(4)}` : ""}
                        </li>
                      ))}
                    </ul>
                    <p>Scores are ranking signals, not calibrated probabilities. Keyword and cosine scores use different scales.</p>
                  </details>
                ) : null}
              </div>
            ) : null}
            {loading ? (
              <div className="loading-state" role="status" aria-live="polite">
                <div className="loading-label">
                  <LoaderCircle className="spin" size={20} aria-hidden="true" />
                  <span>Searching publication records…</span>
                </div>
                <div className="loading-skeleton" aria-hidden="true">
                  <span />
                  <span />
                  <span />
                </div>
              </div>
            ) : pageWorks.length && searchFilters.view === "table" ? (
              <div className="search-table-scroll">
                <table className="search-results-table">
                  <caption>{pageWorks.length} returned publications on page {searchFilters.page} of {totalPages ?? "an unknown number of pages"}</caption>
                  <thead><tr>
                    <th scope="col" aria-sort={searchFilters.sort === "title" ? searchFilters.sortDirection === "asc" ? "ascending" : "descending" : "none"}><button type="button" onClick={() => void runSearch(query, 1, { ...searchFilters, sort: "title", sortDirection: searchFilters.sort === "title" && searchFilters.sortDirection === "asc" ? "desc" : "asc", page: 1 })}>Title</button></th>
                    <th scope="col" aria-sort={searchFilters.sort === "date" ? searchFilters.sortDirection === "asc" ? "ascending" : "descending" : "none"}><button type="button" onClick={() => void runSearch(query, 1, { ...searchFilters, sort: "date", sortDirection: searchFilters.sort === "date" && searchFilters.sortDirection === "asc" ? "desc" : "asc", page: 1 })}>Year</button></th>
                    <th scope="col" aria-sort={searchFilters.sort === "citations" ? searchFilters.sortDirection === "asc" ? "ascending" : "descending" : "none"}><button type="button" onClick={() => void runSearch(query, 1, { ...searchFilters, sort: "citations", sortDirection: searchFilters.sort === "citations" && searchFilters.sortDirection === "asc" ? "desc" : "asc", page: 1 })}>Provider citations</button></th>
                    <th scope="col">Type</th><th scope="col">Language</th><th scope="col">Authors</th><th scope="col">Venue</th><th scope="col">DOI</th><th scope="col">Abstract</th><th scope="col">Full text</th><th scope="col">Open access</th><th scope="col">Retraction</th>
                  </tr></thead>
                  <tbody>{pageWorks.map((work) => <tr key={work.id} className={selectedId === work.id ? "selected" : ""}>
                    <th scope="row"><button type="button" aria-pressed={selectedId === work.id} onClick={() => setSelectedId(work.id)}>{work.title}</button></th>
                    <td>{work.year ?? "Unavailable"}</td><td>{work.providerCitedByCount?.toLocaleString() ?? "Unavailable"}</td><td>{work.type?.replaceAll("_", " ") ?? "Unavailable"}</td><td>{work.language ?? "Unavailable"}</td><td>{work.authors.slice(0, 3).join(", ") || "Unavailable"}</td><td>{work.venue ?? "Unavailable"}</td><td>{work.doi ?? "Unavailable"}</td><td>{work.hasAbstract === true ? "Available" : work.hasAbstract === false ? "Unavailable" : "Unknown"}</td><td>{work.hasFullText === true ? "Available" : work.hasFullText === false ? "Unavailable" : "Unknown"}</td><td>{work.openAccess === true ? "Yes" : work.openAccess === false ? "No" : "Unknown"}</td><td>{work.retracted === true ? "Marked retracted" : work.retracted === false ? "Not marked" : "Unknown"}</td>
                  </tr>)}</tbody>
                </table>
              </div>
            ) : pageWorks.length ? (
              <div className="result-list">
                {pageWorks.map((work, index) => (
                  <button
                    key={work.id}
                    type="button"
                    className={`result-row ${selectedId === work.id ? "selected" : ""}`}
                    onClick={() => setSelectedId(work.id)}
                  >
                    <span className="result-index">
                      {String(index + 1).padStart(2, "0")}
                    </span>
                    <span className="result-copy">
                      <strong>{work.title}</strong>
                      <span>
                        {work.authors.slice(0, 3).join(", ") ||
                          "Author information unavailable"}
                        {work.authors.length > 3 ? " et al." : ""}
                        {work.venue ? (
                          <>
                            <i>·</i>
                            {work.venue}
                          </>
                        ) : null}
                      </span>
                      <small>
                        {work.year ?? "Year unavailable"} <i>·</i>{" "}
                        {work.type?.replaceAll("_", " ") ?? "Type unavailable"}
                        {work.language ? ` · ${work.language}` : " · Language unavailable"}
                        {work.retracted === true ? " · Marked retracted" : work.retracted === false ? " · Not marked retracted" : " · Retraction status unavailable"}
                        {work.doi ? (
                          <>
                            <i>·</i> DOI{" "}
                            {work.doi.replace("https://doi.org/", "")}
                          </>
                        ) : null}
                      </small>
                    </span>
                    <span className="result-count">
                      <strong>
                        {work.providerCitedByCount?.toLocaleString() ?? "—"}
                        {work.providerCitedByCount === null && (
                          <span className="visually-hidden">
                            Provider-reported citation count unavailable
                          </span>
                        )}
                      </strong>
                      <small>cited by¹</small>
                    </span>
                    <ArrowUpRight className="result-arrow" size={15} />
                  </button>
                ))}
              </div>
            ) : response ? (
              <div className="empty-results" role="status">
                <Search size={22} />
                {response.total === 0 ? <><strong>No matching publications in this source scope</strong><p>{response.source} returned no matches. Broader source coverage may differ; unavailable fields are not treated as zero.</p></> : response.total !== null && response.total > 0 ? <><strong>The source reports matches, but returned no records on this page</strong><p>{response.source} reports {response.total.toLocaleString()} matching works. This page may reflect incomplete provider coverage.</p></> : <><strong>No publication records were returned</strong><p>The result total is unavailable, so no-match and incomplete coverage cannot be distinguished.</p></>}
              </div>
            ) : (
              <div className="welcome-state">
                <div className="welcome-mark">
                  <Sparkles size={19} />
                </div>
                <div>
                  <strong>Your next literature review starts here.</strong>
                  <p>
                    Search the OpenAlex works index to explore publication
                    metadata and citation links. The graph only draws
                    relationships confirmed by indexed records.
                  </p>
                </div>
                <button
                  onClick={() => {
                    input.current?.focus();
                    document
                      .getElementById("top")
                      ?.scrollIntoView({ behavior: "smooth" });
                  }}
                >
                  Search papers <ArrowUpRight size={14} />
                </button>
              </div>
            )}
            {response && !loading ? (
              <nav className="search-pagination" aria-label="Search result pages">
                <button type="button" disabled={searchFilters.page <= 1} onClick={() => void runSearch(query, searchFilters.page - 1)}>Previous page</button>
                <span>{totalPages ? `Page ${searchFilters.page} of ${totalPages}` : `Page ${searchFilters.page}; total pages unavailable`}</span>
                <button type="button" disabled={searchFilters.page >= 200 || (totalPages !== null && searchFilters.page >= totalPages) || (totalPages === null && response.works.length < 24)} onClick={() => void runSearch(query, searchFilters.page + 1)}>Next page</button>
              </nav>
            ) : null}
            {response && !loading && totalPages !== null && totalPages > 200 ? <p className="search-coverage-notice">This search is capped at 200 pages (4,800 returned work slots). Narrow filters to browse deeper matches.</p> : null}
            <div className="results-footnote">
              <span>
                ¹ Citation totals are provider-reported. They are not the number
                of links in this graph and do not indicate research quality.
              </span>
              <span>
                Source: OpenAlex <ExternalLink size={11} />
              </span>
            </div>
          </section>

          <section className="provenance-strip" aria-label="Data provenance">
            <div className="provenance-icon">
              <Database size={16} />
            </div>
            <div>
              <strong>Evidence, with its limits.</strong>
              <span>
                {response
                  ? `Retrieved ${new Date(response.retrievedAt).toLocaleString()} from ${response.source}. ${response.datasetReleaseId ? `Indexed release ${response.datasetReleaseId}.` : "The graph includes search results and explicitly expanded works."} Semantic embeddings and citation contexts are not available.`
                  : "Metadata and citation links are fetched live from OpenAlex when you search. Semantic embeddings and citation contexts are not available."}
              </span>
            </div>
            <a
              href="https://help.openalex.org/data/works/"
              aria-label="Read OpenAlex data methodology"
              target="_blank"
              rel="noreferrer"
            >
              Data methodology <ExternalLink size={12} />
            </a>
          </section>
          <footer className="page-footer">
            <span>
              EvidenceGraph <i>·</i> Explore the connections behind scientific
              knowledge.
            </span>
            <span>
              Data: OpenAlex <i>·</i> Citation frequency is not scientific
              validity.
            </span>
          </footer>
        </div>
      </section>
      {notice && (
        <div className="toast" role="status">
          <Check size={15} />
          {notice}
          <button
            aria-label="Dismiss notification"
            onClick={() => setNotice(null)}
          >
            <X size={14} />
          </button>
        </div>
      )}
    </main>
  );
}
