export const WORKSPACE_STORAGE_KEY = "evidencegraph.local-workspaces.v1";
export const MAX_WORKSPACE_FILE_BYTES = 5 * 1024 * 1024;
export const MAX_COLLECTIONS = 50;
export const MAX_COLLECTION_WORKS = 500;
export const MAX_GRAPH_WORKS = 500;
export const MAX_SAVED_WORKSPACES = 50;

export type LocalCollection = {
  id: string;
  name: string;
  tags: string[];
  createdAt: string;
  updatedAt: string;
  works: Array<{
    id: string;
    title: string;
    note: string;
    sourceId?: string | null;
    source?: string | null;
    retrievedAt?: string | null;
    datasetReleaseId?: string | null;
    licenseNote?: string | null;
  }>;
};

export type SavedWorkspace = {
  id: string;
  name: string;
  savedAt: string;
  snapshot: Record<string, unknown>;
};

export type LocalWorkspaceLibrary = {
  version: 1;
  collections: LocalCollection[];
  workspaces: SavedWorkspace[];
};

export const emptyWorkspaceLibrary = (): LocalWorkspaceLibrary => ({
  version: 1,
  collections: [],
  workspaces: [],
});
const EMPTY_LIBRARY = emptyWorkspaceLibrary();
const CHANGE_EVENT = "evidencegraph-workspace-library-change";
let cachedRaw: string | null | undefined;
let cachedLibrary = EMPTY_LIBRARY;

export function subscribeWorkspaceLibrary(listener: () => void) {
  window.addEventListener(CHANGE_EVENT, listener);
  window.addEventListener("storage", listener);
  return () => {
    window.removeEventListener(CHANGE_EVENT, listener);
    window.removeEventListener("storage", listener);
  };
}

export function getWorkspaceLibrarySnapshot(): LocalWorkspaceLibrary {
  const raw = window.localStorage.getItem(WORKSPACE_STORAGE_KEY);
  if (raw === cachedRaw) return cachedLibrary;
  cachedRaw = raw;
  if (!raw) cachedLibrary = EMPTY_LIBRARY;
  else {
    try {
      cachedLibrary = parseWorkspaceLibrary(JSON.parse(raw));
    } catch {
      cachedLibrary = EMPTY_LIBRARY;
    }
  }
  return cachedLibrary;
}

export const getEmptyWorkspaceLibrarySnapshot = () => EMPTY_LIBRARY;

export function writeWorkspaceLibrary(
  storage: Storage,
  library: LocalWorkspaceLibrary,
) {
  const encoded = encodeWorkspaceLibrary(library);
  storage.setItem(WORKSPACE_STORAGE_KEY, encoded);
  cachedRaw = encoded;
  cachedLibrary = library;
  if (typeof window !== "undefined")
    window.dispatchEvent(new Event(CHANGE_EVENT));
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

function isStoredWork(value: unknown): boolean {
  if (!isRecord(value)) return false;
  const nullableString = (field: string) =>
    value[field] === null || typeof value[field] === "string";
  const nullableNumber = (field: string) =>
    value[field] === null || typeof value[field] === "number";
  const nullableBoolean = (field: string) =>
    value[field] === null || typeof value[field] === "boolean";
  const optionalNullableString = (field: string) =>
    value[field] === undefined || nullableString(field);
  const optionalNullableBoolean = (field: string) =>
    value[field] === undefined || nullableBoolean(field);
  const namedEntities = (field: string) =>
    value[field] === undefined ||
    (Array.isArray(value[field]) &&
      value[field].every(
        (entity) => isRecord(entity) && typeof entity.name === "string",
      ));
  return (
    typeof value.id === "string" &&
    value.id.length <= 256 &&
    typeof value.title === "string" &&
    value.title.length <= 2000 &&
    nullableString("doi") &&
    nullableString("type") &&
    nullableString("venue") &&
    nullableString("abstract") &&
    nullableNumber("year") &&
    nullableNumber("providerCitedByCount") &&
    nullableBoolean("openAccess") &&
    nullableBoolean("retracted") &&
    Array.isArray(value.authors) &&
    value.authors.length <= 500 &&
    value.authors.every(
      (author) => typeof author === "string" && author.length <= 500,
    ) &&
    Array.isArray(value.referencedWorks) &&
    value.referencedWorks.length <= 5000 &&
    value.referencedWorks.every(
      (id) => typeof id === "string" && id.length <= 256,
    ) &&
    namedEntities("authorEntities") &&
    namedEntities("institutionEntities") &&
    namedEntities("topicEntities") &&
    (value.topics === undefined ||
      (Array.isArray(value.topics) &&
        value.topics.every((topic) => typeof topic === "string"))) &&
    optionalNullableBoolean("hasAbstract") &&
    optionalNullableBoolean("hasFullText") &&
    optionalNullableString("language") &&
    (value.sourceId === undefined || typeof value.sourceId === "string")
  );
}

export function parseWorkspaceLibrary(value: unknown): LocalWorkspaceLibrary {
  if (!isRecord(value) || value.version !== 1)
    throw new Error("Unsupported workspace file version.");
  if (!Array.isArray(value.collections) || !Array.isArray(value.workspaces))
    throw new Error("Workspace file is missing collections or saved sessions.");
  if (
    value.collections.length > MAX_COLLECTIONS ||
    value.workspaces.length > MAX_SAVED_WORKSPACES
  )
    throw new Error("Workspace file exceeds the collection or session limit.");
  const ids = new Set<string>();
  const collections = value.collections.map((item): LocalCollection => {
    if (
      !isRecord(item) ||
      typeof item.id !== "string" ||
      typeof item.name !== "string" ||
      !Array.isArray(item.tags) ||
      !Array.isArray(item.works)
    )
      throw new Error("Workspace file contains an invalid collection.");
    if (
      !item.id ||
      item.id.length > 100 ||
      !item.name.trim() ||
      item.name.length > 100 ||
      item.tags.length > 20 ||
      item.works.length > MAX_COLLECTION_WORKS
    )
      throw new Error("A collection exceeds the allowed limits.");
    if (ids.has(item.id))
      throw new Error("Workspace file contains duplicate identifiers.");
    ids.add(item.id);
    const tags = item.tags.map((tag) => {
      if (typeof tag !== "string" || !tag.trim() || tag.length > 40)
        throw new Error("Collection tags must be 1–40 characters.");
      return tag.trim();
    });
    const workIds = new Set<string>();
    const works = item.works.map((work) => {
      if (
        !isRecord(work) ||
        typeof work.id !== "string" ||
        typeof work.title !== "string" ||
        typeof work.note !== "string" ||
        work.id.length > 256 ||
        work.title.length > 2000 ||
        work.note.length > 5000 ||
        [
          "sourceId",
          "source",
          "retrievedAt",
          "datasetReleaseId",
          "licenseNote",
        ].some(
          (key) =>
            work[key] !== undefined &&
            work[key] !== null &&
            (typeof work[key] !== "string" ||
              (work[key] as string).length > 2000),
        )
      )
        throw new Error("Workspace file contains an invalid collection item.");
      if (workIds.has(work.id))
        throw new Error("A collection contains the same work more than once.");
      workIds.add(work.id);
      return {
        id: work.id,
        title: work.title,
        note: work.note,
        sourceId: typeof work.sourceId === "string" ? work.sourceId : null,
        source: typeof work.source === "string" ? work.source : null,
        retrievedAt:
          typeof work.retrievedAt === "string" ? work.retrievedAt : null,
        datasetReleaseId:
          typeof work.datasetReleaseId === "string"
            ? work.datasetReleaseId
            : null,
        licenseNote:
          typeof work.licenseNote === "string" ? work.licenseNote : null,
      };
    });
    return {
      id: item.id,
      name: item.name.trim(),
      tags,
      createdAt:
        typeof item.createdAt === "string"
          ? item.createdAt
          : new Date(0).toISOString(),
      updatedAt:
        typeof item.updatedAt === "string"
          ? item.updatedAt
          : new Date(0).toISOString(),
      works,
    };
  });
  const workspaces = value.workspaces.map((item): SavedWorkspace => {
    if (
      !isRecord(item) ||
      typeof item.id !== "string" ||
      typeof item.name !== "string" ||
      !isRecord(item.snapshot)
    )
      throw new Error("Workspace file contains an invalid saved session.");
    if (
      !item.id ||
      item.id.length > 100 ||
      !item.name.trim() ||
      item.name.length > 100 ||
      ids.has(item.id)
    )
      throw new Error(
        "Saved session identifiers and names must be unique and no longer than 100 characters.",
      );
    const snapshot = item.snapshot;
    if (typeof snapshot.query !== "string" || snapshot.query.length > 240)
      throw new Error("A saved session has an invalid search query.");
    const response = snapshot.response;
    if (response !== null) {
      if (
        !isRecord(response) ||
        !Array.isArray(response.works) ||
        response.works.length > MAX_GRAPH_WORKS ||
        typeof response.source !== "string" ||
        typeof response.retrievedAt !== "string" ||
        (response.datasetReleaseId !== null &&
          typeof response.datasetReleaseId !== "string")
      )
        throw new Error(
          "A saved session has invalid source records or release provenance.",
        );
      if (response.works.some((work) => !isStoredWork(work)))
        throw new Error(
          "A saved session contains an invalid publication record.",
        );
    }
    if (
      !Array.isArray(snapshot.expandedWorks) ||
      snapshot.expandedWorks.length > MAX_GRAPH_WORKS
    )
      throw new Error("A saved session exceeds the expanded-work limit.");
    if (snapshot.expandedWorks.some((work) => !isStoredWork(work)))
      throw new Error(
        "A saved session contains invalid expanded publication records.",
      );
    const filters = snapshot.searchFilters;
    const filterStrings = [
      "identifier",
      "authorId",
      "venueId",
      "institutionId",
      "topicId",
      "language",
      "publicationType",
      "fromDate",
      "toDate",
      "minCitations",
      "maxCitations",
    ];
    if (
      !isRecord(filters) ||
      filterStrings.some(
        (key) =>
          typeof filters[key] !== "string" ||
          (filters[key] as string).length > 256,
      ) ||
      !["any", "true", "false"].includes(String(filters.openAccess)) ||
      !["any", "true", "false"].includes(String(filters.abstract)) ||
      !["any", "true", "false"].includes(String(filters.fullText)) ||
      !["any", "true", "false"].includes(String(filters.retracted)) ||
      !["relevance", "date", "citations", "title"].includes(
        String(filters.sort),
      ) ||
      !["asc", "desc"].includes(String(filters.sortDirection)) ||
      !Number.isInteger(filters.page) ||
      (filters.page as number) < 1 ||
      (filters.page as number) > 10000 ||
      !["list", "table"].includes(String(filters.view)) ||
      !Array.isArray(snapshot.comparisonIds) ||
      snapshot.comparisonIds.length > 4 ||
      snapshot.comparisonIds.some(
        (id) => typeof id !== "string" || id.length > 256,
      )
    )
      throw new Error("A saved session has invalid filters or selected works.");
    if (
      !Array.isArray(snapshot.graphNodeIds) ||
      snapshot.graphNodeIds.length > MAX_GRAPH_WORKS ||
      snapshot.graphNodeIds.some(
        (id) => typeof id !== "string" || id.length > 256,
      ) ||
      new Set(snapshot.graphNodeIds).size !== snapshot.graphNodeIds.length ||
      !Array.isArray(snapshot.graphNodes) ||
      snapshot.graphNodes.length > MAX_GRAPH_WORKS ||
      !Array.isArray(snapshot.graphEdges) ||
      snapshot.graphEdges.length > 250000
    )
      throw new Error("A saved session exceeds graph size limits.");
    const graphNodeIds = snapshot.graphNodeIds as string[];
    const graphNodes = snapshot.graphNodes as unknown[];
    const graphEdges = snapshot.graphEdges as unknown[];
    if (
      graphNodes.some(
        (node) =>
          !isRecord(node) ||
          typeof node.id !== "string" ||
          node.id.length > 256 ||
          typeof node.x !== "number" ||
          !Number.isFinite(node.x) ||
          Math.abs(node.x) > 10000 ||
          typeof node.y !== "number" ||
          !Number.isFinite(node.y) ||
          Math.abs(node.y) > 10000,
      )
    )
      throw new Error("A saved session has invalid graph node positions.");
    if (
      graphNodes.length !== graphNodeIds.length ||
      graphNodes.some(
        (node) => !isRecord(node) || !graphNodeIds.includes(node.id as string),
      ) ||
      graphEdges.some(
        (edge) =>
          !Array.isArray(edge) ||
          edge.length !== 2 ||
          edge.some(
            (id) => typeof id !== "string" || !graphNodeIds.includes(id),
          ),
      )
    )
      throw new Error(
        "A saved session has invalid graph edges or node identifiers.",
      );
    const camera = snapshot.graphCamera;
    if (
      !Array.isArray(snapshot.relationshipTypes) ||
      snapshot.relationshipTypes.length > 20 ||
      !isRecord(camera) ||
      ["x", "y", "ratio", "angle"].some(
        (key) =>
          typeof camera[key] !== "number" ||
          !Number.isFinite(camera[key]) ||
          Math.abs(camera[key] as number) > 10000,
      ) ||
      typeof snapshot.graphLayout !== "string" ||
      snapshot.graphLayout.length > 100
    )
      throw new Error("A saved session has invalid graph settings.");
    if (
      (camera.ratio as number) < 0.01 ||
      (camera.ratio as number) > 100 ||
      snapshot.relationshipTypes.some(
        (type) => typeof type !== "string" || type.length > 40,
      )
    )
      throw new Error("A saved session has unsupported graph settings.");
    if (
      !isRecord(snapshot.timelineState) ||
      !Array.isArray(snapshot.annotations) ||
      snapshot.annotations.length > 2500
    )
      throw new Error(
        "A saved session has invalid timeline or annotation data.",
      );
    if (
      snapshot.annotations.some(
        (annotation) =>
          !isRecord(annotation) ||
          typeof annotation.collectionId !== "string" ||
          typeof annotation.workId !== "string" ||
          typeof annotation.note !== "string" ||
          annotation.note.length > 5000,
      )
    )
      throw new Error("A saved session contains an invalid annotation.");
    if (
      typeof snapshot.dark !== "boolean" ||
      ![
        "network",
        "timeline",
        "flows",
        "metadata",
        "alluvial",
        "textmap",
        "distribution",
        "relationships",
        "paths",
        "communities",
        "analytics",
        "comparison",
      ].includes(String(snapshot.chartMode))
    )
      throw new Error("A saved session has invalid display settings.");
    ids.add(item.id);
    return {
      id: item.id,
      name: item.name.trim(),
      savedAt:
        typeof item.savedAt === "string"
          ? item.savedAt
          : new Date(0).toISOString(),
      snapshot,
    };
  });
  return { version: 1, collections, workspaces };
}

export function readWorkspaceLibrary(storage: Storage): LocalWorkspaceLibrary {
  const raw = storage.getItem(WORKSPACE_STORAGE_KEY);
  if (!raw) return emptyWorkspaceLibrary();
  try {
    return parseWorkspaceLibrary(JSON.parse(raw));
  } catch {
    return emptyWorkspaceLibrary();
  }
}

export function encodeWorkspaceLibrary(library: LocalWorkspaceLibrary): string {
  const data = JSON.stringify(parseWorkspaceLibrary(library));
  if (new Blob([data]).size > MAX_WORKSPACE_FILE_BYTES)
    throw new Error("Workspace file exceeds the 5 MB limit.");
  return data;
}
