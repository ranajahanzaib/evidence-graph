export type CommunityWork = {
  id: string;
  title: string;
  topics?: string[];
  venue: string | null;
  referencedWorks: string[];
};

export type CitationCommunity = {
  id: string;
  works: CommunityWork[];
  internalEdges: number;
  topicCoverage: number;
};

export type CitationEvidence = {
  citingWorkId: string;
  citingTitle: string;
  citedWorkId: string;
  citedTitle: string;
};

export type CitationFlow = {
  from: string;
  to: string;
  edges: CitationEvidence[];
};

export type FlowDimension = "topic" | "venue";

const stableCompare = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

export function detectCitationCommunities(
  works: CommunityWork[],
): CitationCommunity[] {
  const byId = new Map(works.map((work) => [work.id, work]));
  const adjacent = new Map(works.map((work) => [work.id, new Set<string>()]));
  for (const work of works) {
    for (const targetId of new Set(work.referencedWorks)) {
      if (targetId === work.id || !byId.has(targetId)) continue;
      adjacent.get(work.id)?.add(targetId);
      adjacent.get(targetId)?.add(work.id);
    }
  }

  const communities: CitationCommunity[] = [];
  const visited = new Set<string>();
  const startingIds = works.map((work) => work.id).sort();
  for (const startId of startingIds) {
    if (visited.has(startId)) continue;
    const queue = [startId];
    const memberIds = new Set([startId]);
    visited.add(startId);
    for (let head = 0; head < queue.length; head += 1) {
      const currentId = queue[head];
      for (const neighborId of [...(adjacent.get(currentId) ?? [])].sort()) {
        if (visited.has(neighborId)) continue;
        visited.add(neighborId);
        memberIds.add(neighborId);
        queue.push(neighborId);
      }
    }

    const members = [...memberIds]
      .map((id) => byId.get(id)!)
      .sort((a, b) =>
        stableCompare(a.title || a.id, b.title || b.id) || stableCompare(a.id, b.id),
      );
    const memberSet = new Set(memberIds);
    let internalEdges = 0;
    for (const work of members) {
      internalEdges += new Set(work.referencedWorks.filter((id) => id !== work.id && memberSet.has(id))).size;
    }
    communities.push({
      id: [...memberIds].sort()[0],
      works: members,
      internalEdges,
      topicCoverage: members.filter((work) => work.topics?.length).length,
    });
  }
  return communities.sort(
    (a, b) => b.works.length - a.works.length || stableCompare(a.id, b.id),
  );
}

export function deriveCitationFlows(
  works: CommunityWork[],
  dimension: FlowDimension,
): { flows: CitationFlow[]; observedEdges: number; classifiedEdges: number } {
  const byId = new Map(works.map((work) => [work.id, work]));
  const groups = new Map<string, CitationFlow>();
  let observedEdges = 0;
  let classifiedEdges = 0;
  for (const citing of works) {
    for (const citedId of new Set(citing.referencedWorks)) {
      const cited = byId.get(citedId);
      if (!cited || cited.id === citing.id) continue;
      observedEdges += 1;
      const sourceLabel = flowLabel(citing, dimension);
      const targetLabel = flowLabel(cited, dimension);
      if (!sourceLabel || !targetLabel) continue;
      classifiedEdges += 1;
      const key = JSON.stringify([sourceLabel, targetLabel]);
      const group = groups.get(key) ?? {
        from: sourceLabel,
        to: targetLabel,
        edges: [],
      };
      group.edges.push({
        citingWorkId: citing.id,
        citingTitle: citing.title,
        citedWorkId: cited.id,
        citedTitle: cited.title,
      });
      groups.set(key, group);
    }
  }
  const flows = [...groups.values()]
    .map((flow) => ({
      ...flow,
      edges: flow.edges.sort(
        (a, b) => stableCompare(a.citingTitle, b.citingTitle) || stableCompare(a.citedTitle, b.citedTitle),
      ),
    }))
    .sort((a, b) => b.edges.length - a.edges.length || stableCompare(a.from, b.from) || stableCompare(a.to, b.to));
  return { flows, observedEdges, classifiedEdges };
}

function flowLabel(work: CommunityWork, dimension: FlowDimension) {
  return dimension === "topic" ? work.topics?.[0] ?? null : work.venue;
}
