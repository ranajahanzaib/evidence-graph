export type AnalyticsWork = {
  id: string;
  title: string;
  year: number | null;
  referencedWorks: string[];
};

export type GraphAnalytics = {
  nodeCount: number;
  edgeCount: number;
  density: number;
  weakComponentCount: number;
  componentSizes: number[];
  communitySizes: Array<{ community: string; size: number }>;
  degreeDistribution: Array<{ degree: number; nodes: number }>;
  degreeAssortativity: number | null;
  meanCitationAge: number | null;
  medianCitationAge: number | null;
  citationAgeCoverage: number;
  chronologyAnomalies: number;
  clusteringMean: number | null;
  clusteringCoverage: number;
  nodes: Array<{
    id: string;
    title: string;
    inDegree: number;
    outDegree: number;
    pageRank: number;
    betweenness: number;
    clustering: number | null;
    community: string;
  }>;
  crossCommunityEdges: Array<{
    fromCommunity: string;
    toCommunity: string;
    edgeCount: number;
  }>;
};

const compare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
const median = (values: number[]) => {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
};

function pearson(x: number[], y: number[]): number | null {
  if (x.length < 2 || x.length !== y.length) return null;
  const meanX = x.reduce((sum, value) => sum + value, 0) / x.length;
  const meanY = y.reduce((sum, value) => sum + value, 0) / y.length;
  let covariance = 0;
  let varianceX = 0;
  let varianceY = 0;
  for (let index = 0; index < x.length; index += 1) {
    const dx = x[index] - meanX;
    const dy = y[index] - meanY;
    covariance += dx * dy;
    varianceX += dx * dx;
    varianceY += dy * dy;
  }
  if (varianceX === 0 || varianceY === 0) return null;
  return covariance / Math.sqrt(varianceX * varianceY);
}

function pageRank(ids: string[], outgoing: Map<string, Set<string>>, incoming: Map<string, Set<string>>) {
  const count = ids.length;
  let scores = new Map(ids.map((id) => [id, 1 / count]));
  for (let iteration = 0; iteration < 100; iteration += 1) {
    const danglingShare = ids
      .filter((id) => outgoing.get(id)!.size === 0)
      .reduce((sum, id) => sum + scores.get(id)!, 0) / count;
    const next = new Map<string, number>();
    let difference = 0;
    for (const id of ids) {
      const linkedShare = [...incoming.get(id)!].reduce(
        (sum, sourceId) => sum + scores.get(sourceId)! / outgoing.get(sourceId)!.size,
        0,
      );
      const score = 0.15 / count + 0.85 * (danglingShare + linkedShare);
      next.set(id, score);
      difference += Math.abs(score - scores.get(id)!);
    }
    scores = next;
    if (difference < 1e-10) break;
  }
  return scores;
}

function betweenness(ids: string[], outgoing: Map<string, Set<string>>) {
  const centrality = new Map(ids.map((id) => [id, 0]));
  for (const source of ids) {
    const stack: string[] = [];
    const predecessors = new Map(ids.map((id) => [id, [] as string[]]));
    const paths = new Map(ids.map((id) => [id, 0]));
    const distance = new Map(ids.map((id) => [id, -1]));
    paths.set(source, 1);
    distance.set(source, 0);
    const queue = [source];
    for (let head = 0; head < queue.length; head += 1) {
      const current = queue[head];
      stack.push(current);
      for (const neighbor of outgoing.get(current)!) {
        if (distance.get(neighbor) === -1) {
          distance.set(neighbor, distance.get(current)! + 1);
          queue.push(neighbor);
        }
        if (distance.get(neighbor) === distance.get(current)! + 1) {
          paths.set(neighbor, paths.get(neighbor)! + paths.get(current)!);
          predecessors.get(neighbor)!.push(current);
        }
      }
    }
    const dependency = new Map(ids.map((id) => [id, 0]));
    while (stack.length) {
      const target = stack.pop()!;
      for (const predecessor of predecessors.get(target)!) {
        const contribution = (paths.get(predecessor)! / paths.get(target)!) * (1 + dependency.get(target)!);
        dependency.set(predecessor, dependency.get(predecessor)! + contribution);
      }
      if (target !== source) centrality.set(target, centrality.get(target)! + dependency.get(target)!);
    }
  }
  const normalization = ids.length > 2 ? 1 / ((ids.length - 1) * (ids.length - 2)) : 0;
  for (const id of ids) centrality.set(id, centrality.get(id)! * normalization);
  return centrality;
}

function modularityCommunities(ids: string[], adjacency: Map<string, Set<string>>) {
  const degree = new Map(ids.map((id) => [id, adjacency.get(id)!.size]));
  const edgeCount = [...degree.values()].reduce((sum, value) => sum + value, 0) / 2;
  const groups = ids.map((id) => new Set([id]));
  if (!edgeCount) return groups;
  const groupOf = () => new Map([...groups.flatMap((group, index) => [...group].map((id) => [id, index] as const))]);
  while (true) {
    const owner = groupOf();
    const volume = groups.map((group) => [...group].reduce((sum, id) => sum + degree.get(id)!, 0));
    const between = new Map<string, number>();
    for (const id of ids) {
      for (const neighbor of adjacency.get(id)!) {
        if (compare(id, neighbor) >= 0) continue;
        const left = owner.get(id)!;
        const right = owner.get(neighbor)!;
        if (left === right) continue;
        const key = `${Math.min(left, right)}:${Math.max(left, right)}`;
        between.set(key, (between.get(key) ?? 0) + 1);
      }
    }
    let bestGain = 0;
    let bestPair: [number, number] | null = null;
    for (const [key, edges] of between) {
      const [left, right] = key.split(":").map(Number);
      const gain = edges / edgeCount - (volume[left] * volume[right]) / (2 * edgeCount * edgeCount);
      if (gain > bestGain + 1e-12 || (Math.abs(gain - bestGain) <= 1e-12 && bestPair && `${left}:${right}` < `${bestPair[0]}:${bestPair[1]}`)) {
        bestGain = gain;
        bestPair = [left, right];
      }
    }
    if (!bestPair || bestGain <= 0) break;
    const [left, right] = bestPair;
    groups[left] = new Set([...groups[left], ...groups[right]]);
    groups.splice(right, 1);
  }
  return groups.sort((a, b) => compare([...a].sort()[0], [...b].sort()[0]));
}

export function deriveGraphAnalytics(works: AnalyticsWork[]): GraphAnalytics {
  const byId = new Map(works.map((work) => [work.id, work]));
  const ids = [...byId.keys()].sort(compare);
  if (!ids.length) {
    return {
      nodeCount: 0, edgeCount: 0, density: 0, weakComponentCount: 0,
      componentSizes: [], communitySizes: [], degreeDistribution: [], degreeAssortativity: null,
      meanCitationAge: null, medianCitationAge: null, citationAgeCoverage: 0,
      chronologyAnomalies: 0, clusteringMean: null, clusteringCoverage: 0,
      nodes: [], crossCommunityEdges: [],
    };
  }
  const outgoing = new Map(ids.map((id) => [id, new Set<string>()]));
  const incoming = new Map(ids.map((id) => [id, new Set<string>()]));
  const adjacency = new Map(ids.map((id) => [id, new Set<string>()]));
  const edges: Array<[string, string]> = [];
  for (const work of byId.values()) {
    for (const citedId of new Set(work.referencedWorks)) {
      if (citedId === work.id || !byId.has(citedId)) continue;
      outgoing.get(work.id)!.add(citedId);
      incoming.get(citedId)!.add(work.id);
      adjacency.get(work.id)!.add(citedId);
      adjacency.get(citedId)!.add(work.id);
      edges.push([work.id, citedId]);
    }
  }

  const communities = modularityCommunities(ids, adjacency);
  const componentSizes: number[] = [];
  const visited = new Set<string>();
  for (const start of ids) {
    if (visited.has(start)) continue;
    visited.add(start);
    const queue = [start];
    for (let head = 0; head < queue.length; head += 1) {
      for (const neighbor of adjacency.get(queue[head])!) {
        if (visited.has(neighbor)) continue;
        visited.add(neighbor);
        queue.push(neighbor);
      }
    }
    componentSizes.push(queue.length);
  }
  componentSizes.sort((a, b) => b - a);
  const communityById = new Map<string, string>();
  communities.forEach((members, index) => {
    for (const id of members) communityById.set(id, `C${index + 1}`);
  });
  const crossEdges = new Map<string, number>();
  for (const [source, target] of edges) {
    const fromCommunity = communityById.get(source)!;
    const toCommunity = communityById.get(target)!;
    if (fromCommunity === toCommunity) continue;
    const key = JSON.stringify([fromCommunity, toCommunity]);
    crossEdges.set(key, (crossEdges.get(key) ?? 0) + 1);
  }

  const citationAges: number[] = [];
  let chronologyAnomalies = 0;
  for (const [citingId, citedId] of edges) {
    const citingYear = byId.get(citingId)!.year;
    const citedYear = byId.get(citedId)!.year;
    if (citingYear === null || citedYear === null) continue;
    const age = citingYear - citedYear;
    citationAges.push(age);
    if (age < 0) chronologyAnomalies += 1;
  }

  const localClustering = new Map<string, number | null>();
  for (const id of ids) {
    const neighbors = [...adjacency.get(id)!];
    if (neighbors.length < 2) {
      localClustering.set(id, null);
      continue;
    }
    let connectedPairs = 0;
    for (let left = 0; left < neighbors.length; left += 1) {
      for (let right = left + 1; right < neighbors.length; right += 1) {
        if (adjacency.get(neighbors[left])!.has(neighbors[right])) connectedPairs += 1;
      }
    }
    localClustering.set(id, connectedPairs / ((neighbors.length * (neighbors.length - 1)) / 2));
  }
  const clusteringValues = [...localClustering.values()].filter((value): value is number => value !== null);
  const totalDegree = ids.map((id) => outgoing.get(id)!.size + incoming.get(id)!.size);
  const degreeCounts = new Map<number, number>();
  for (const degreeValue of totalDegree) degreeCounts.set(degreeValue, (degreeCounts.get(degreeValue) ?? 0) + 1);
  const pagerank = pageRank(ids, outgoing, incoming);
  const between = betweenness(ids, outgoing);
  const sourceDegrees = edges.map(([source]) => outgoing.get(source)!.size);
  const targetDegrees = edges.map(([, target]) => incoming.get(target)!.size);

  return {
    nodeCount: ids.length,
    edgeCount: edges.length,
    density: ids.length > 1 ? edges.length / (ids.length * (ids.length - 1)) : 0,
    weakComponentCount: componentSizes.length,
    componentSizes,
    communitySizes: communities.map((group, index) => ({ community: `C${index + 1}`, size: group.size })),
    degreeDistribution: [...degreeCounts].map(([degreeValue, nodes]) => ({ degree: degreeValue, nodes })).sort((a, b) => a.degree - b.degree),
    degreeAssortativity: pearson(sourceDegrees, targetDegrees),
    meanCitationAge: citationAges.length ? citationAges.reduce((sum, value) => sum + value, 0) / citationAges.length : null,
    medianCitationAge: median(citationAges),
    citationAgeCoverage: citationAges.length,
    chronologyAnomalies,
    clusteringMean: clusteringValues.length ? clusteringValues.reduce((sum, value) => sum + value, 0) / clusteringValues.length : null,
    clusteringCoverage: clusteringValues.length,
    nodes: ids.map((id) => ({
      id,
      title: byId.get(id)!.title,
      inDegree: incoming.get(id)!.size,
      outDegree: outgoing.get(id)!.size,
      pageRank: pagerank.get(id)!,
      betweenness: between.get(id)!,
      clustering: localClustering.get(id)!,
      community: communityById.get(id)!,
    })).sort((a, b) => b.pageRank - a.pageRank || compare(a.title, b.title) || compare(a.id, b.id)),
    crossCommunityEdges: [...crossEdges]
      .map(([key, edgeCount]) => {
        const [fromCommunity, toCommunity] = JSON.parse(key) as [string, string];
        return { fromCommunity, toCommunity, edgeCount };
      })
      .sort((a, b) => compare(a.fromCommunity, b.fromCommunity) || compare(a.toCommunity, b.toCommunity)),
  };
}
