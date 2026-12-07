export type CitationPathLimits = {
  maxDepth: number;
  maxNodes: number;
  maxEdges: number;
  maxTimeMs: number;
};

export type CitationPathResult = {
  status: "found" | "not-found-complete" | "not-found-limited";
  workIds: string[];
  exploredNodes: number;
  exploredEdges: number;
  limits: CitationPathLimits;
};

export const DEFAULT_CITATION_PATH_LIMITS: CitationPathLimits = {
  maxDepth: 6,
  maxNodes: 200,
  maxEdges: 1000,
  maxTimeMs: 250,
};

export function findShortestCitationPath(
  works: Array<{ id: string; referencedWorks: string[] }>,
  startId: string,
  targetId: string,
  limits: CitationPathLimits = DEFAULT_CITATION_PATH_LIMITS,
): CitationPathResult {
  const boundedLimits: CitationPathLimits = {
    maxDepth: Math.max(1, Math.min(8, Math.trunc(limits.maxDepth) || 1)),
    maxNodes: Math.max(1, Math.min(500, Math.trunc(limits.maxNodes) || 1)),
    maxEdges: Math.max(1, Math.min(2500, Math.trunc(limits.maxEdges) || 1)),
    maxTimeMs: Math.max(10, Math.min(500, Math.trunc(limits.maxTimeMs) || 10)),
  };
  const now = () => (typeof performance === "undefined" ? Date.now() : performance.now());
  const startedAt = now();
  const byId = new Map(works.map((work) => [work.id, work]));
  const emptyResult = (
    status: CitationPathResult["status"],
    workIds: string[] = [],
    exploredNodes = 0,
    exploredEdges = 0,
  ): CitationPathResult => ({
    status,
    workIds,
    exploredNodes,
    exploredEdges,
    limits: boundedLimits,
  });
  if (!byId.has(startId) || !byId.has(targetId)) {
    return emptyResult("not-found-complete");
  }
  if (startId === targetId) {
    return emptyResult("found", [startId], 1, 0);
  }

  const queue = [startId];
  const distance = new Map([[startId, 0]]);
  const previous = new Map<string, string>();
  let head = 0;
  let exploredEdges = 0;
  let depthLimited = false;
  let nodeLimited = false;
  let edgeLimited = false;
  let timeLimited = false;

  while (head < queue.length) {
    if (now() - startedAt >= boundedLimits.maxTimeMs) {
      timeLimited = true;
      break;
    }
    const currentId = queue[head++];
    const currentDistance = distance.get(currentId) ?? 0;
    const current = byId.get(currentId);
    if (!current) continue;
    const neighbors = [...new Set(current.referencedWorks)]
      .filter((id) => id !== currentId && byId.has(id))
      .sort((a, b) => a.localeCompare(b));

    if (currentDistance >= boundedLimits.maxDepth) {
      if (neighbors.some((id) => !distance.has(id))) depthLimited = true;
      continue;
    }

    for (const neighborId of neighbors) {
      if (now() - startedAt >= boundedLimits.maxTimeMs) {
        timeLimited = true;
        break;
      }
      if (exploredEdges >= boundedLimits.maxEdges) {
        edgeLimited = true;
        break;
      }
      exploredEdges += 1;
      if (distance.has(neighborId)) continue;
      if (distance.size >= boundedLimits.maxNodes) {
        nodeLimited = true;
        break;
      }
      distance.set(neighborId, currentDistance + 1);
      previous.set(neighborId, currentId);
      if (neighborId === targetId) {
        const workIds = [targetId];
        let cursor = targetId;
        while (cursor !== startId) {
          cursor = previous.get(cursor)!;
          workIds.push(cursor);
        }
        workIds.reverse();
        return emptyResult("found", workIds, distance.size, exploredEdges);
      }
      queue.push(neighborId);
    }
    if (nodeLimited || edgeLimited || timeLimited) break;
  }

  const limited = depthLimited || nodeLimited || edgeLimited || timeLimited;
  return emptyResult(
    limited ? "not-found-limited" : "not-found-complete",
    [],
    distance.size,
    exploredEdges,
  );
}
