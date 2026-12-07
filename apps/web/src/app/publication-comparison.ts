export type ComparisonWork = {
  id: string;
  title: string;
  sourceId?: string;
  doi: string | null;
  year: number | null;
  type: string | null;
  providerCitedByCount: number | null;
  authors: string[];
  topics?: string[];
  venue: string | null;
  openAccess: boolean | null;
  retracted: boolean | null;
  referencedWorks: string[];
  abstract: string | null;
};

export type PairComparison = {
  firstWorkId: string;
  secondWorkId: string;
  directCitation: "first-cites-second" | "second-cites-first" | "both" | "none";
  sharedReferenceIds: string[];
  sharedCiterWorks: Array<{ id: string; title: string }>;
};

export type WorkNeighborhood = {
  workId: string;
  outgoingLoaded: Array<{ id: string; title: string }>;
  incomingLoaded: Array<{ id: string; title: string }>;
  referenceIdsOutsideLoadedGraph: string[];
};

const compareText = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

export function derivePublicationComparison(
  selectedWorks: ComparisonWork[],
  graphWorks: ComparisonWork[],
): { pairs: PairComparison[]; neighborhoods: WorkNeighborhood[] } {
  const graphById = new Map(graphWorks.map((work) => [work.id, work]));
  const graphReferences = new Map(
    graphWorks.map((work) => [work.id, new Set(work.referencedWorks)]),
  );
  const selectedIds = new Set(selectedWorks.map((work) => work.id));
  const pairs: PairComparison[] = [];
  for (let firstIndex = 0; firstIndex < selectedWorks.length; firstIndex += 1) {
    const first = selectedWorks[firstIndex];
    for (let secondIndex = firstIndex + 1; secondIndex < selectedWorks.length; secondIndex += 1) {
      const second = selectedWorks[secondIndex];
      const firstReferences = new Set(first.referencedWorks.filter((id) => id !== first.id));
      const secondReferences = new Set(second.referencedWorks.filter((id) => id !== second.id));
      const firstCitesSecond = firstReferences.has(second.id);
      const secondCitesFirst = secondReferences.has(first.id);
      const sharedReferenceIds = [...firstReferences]
        .filter((id) => secondReferences.has(id))
        .sort(compareText);
      const sharedCiterWorks = graphWorks
        .filter((work) =>
          !selectedIds.has(work.id) &&
          graphReferences.get(work.id)?.has(first.id) &&
          graphReferences.get(work.id)?.has(second.id),
        )
        .map(({ id, title }) => ({ id, title }))
        .sort((a, b) => compareText(a.title, b.title) || compareText(a.id, b.id));
      pairs.push({
        firstWorkId: first.id,
        secondWorkId: second.id,
        directCitation: firstCitesSecond && secondCitesFirst
          ? "both"
          : firstCitesSecond
            ? "first-cites-second"
            : secondCitesFirst
              ? "second-cites-first"
              : "none",
        sharedReferenceIds,
        sharedCiterWorks,
      });
    }
  }

  const neighborhoods = selectedWorks.map((work) => {
    const outgoingIds = new Set(work.referencedWorks.filter((id) => graphById.has(id) && id !== work.id));
    const incomingWorks = graphWorks.filter(
      (candidate) => candidate.id !== work.id && candidate.referencedWorks.includes(work.id),
    );
    const outsideIds = [...new Set(work.referencedWorks.filter((id) => !graphById.has(id)))].sort(compareText);
    return {
      workId: work.id,
      outgoingLoaded: [...outgoingIds]
        .map((id) => graphById.get(id)!)
        .map(({ id, title }) => ({ id, title }))
        .sort((a, b) => compareText(a.title, b.title) || compareText(a.id, b.id)),
      incomingLoaded: incomingWorks
        .map(({ id, title }) => ({ id, title }))
        .sort((a, b) => compareText(a.title, b.title) || compareText(a.id, b.id)),
      referenceIdsOutsideLoadedGraph: outsideIds,
    };
  });
  return { pairs, neighborhoods };
}
