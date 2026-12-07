export type SharedWorkRelationship = {
  firstWorkId: string;
  firstWorkTitle: string;
  secondWorkId: string;
  secondWorkTitle: string;
  sharedCount: number;
  jaccard: number;
  cosine: number;
  sharedEvidence: string[];
};

export function deriveCitationRelationshipMetrics(
  works: Array<{ id: string; title: string; referencedWorks: string[] }>,
): {
  coCitation: SharedWorkRelationship[];
  bibliographicCoupling: SharedWorkRelationship[];
} {
  const citersByWork = new Map<string, Set<string>>();
  const referencesByWork = new Map(
    works.map((work) => [
      work.id,
      new Set(work.referencedWorks.filter((id) => id !== work.id)),
    ]),
  );

  for (const citingWork of works) {
    for (const citedId of new Set(citingWork.referencedWorks)) {
      if (citedId === citingWork.id) continue;
      const citers = citersByWork.get(citedId) ?? new Set<string>();
      citers.add(citingWork.id);
      citersByWork.set(citedId, citers);
    }
  }

  const coCitation: SharedWorkRelationship[] = [];
  const bibliographicCoupling: SharedWorkRelationship[] = [];
  for (let firstIndex = 0; firstIndex < works.length; firstIndex += 1) {
    const first = works[firstIndex];
    for (let secondIndex = firstIndex + 1; secondIndex < works.length; secondIndex += 1) {
      const second = works[secondIndex];
      const coCited = sharedMetrics(
        first,
        second,
        citersByWork.get(first.id) ?? new Set(),
        citersByWork.get(second.id) ?? new Set(),
      );
      if (coCited) coCitation.push(coCited);

      const coupling = sharedMetrics(
        first,
        second,
        referencesByWork.get(first.id) ?? new Set(),
        referencesByWork.get(second.id) ?? new Set(),
      );
      if (coupling) bibliographicCoupling.push(coupling);
    }
  }

  const strongestFirst = (a: SharedWorkRelationship, b: SharedWorkRelationship) =>
    b.sharedCount - a.sharedCount ||
    b.jaccard - a.jaccard ||
    a.firstWorkTitle.localeCompare(b.firstWorkTitle) ||
    a.secondWorkTitle.localeCompare(b.secondWorkTitle);
  coCitation.sort(strongestFirst);
  bibliographicCoupling.sort(strongestFirst);
  return { coCitation, bibliographicCoupling };
}

function sharedMetrics(
  first: { id: string; title: string },
  second: { id: string; title: string },
  firstEvidence: Set<string>,
  secondEvidence: Set<string>,
): SharedWorkRelationship | null {
  const sharedEvidence = [...firstEvidence].filter((id) =>
    secondEvidence.has(id),
  );
  if (!sharedEvidence.length) return null;

  const unionCount = firstEvidence.size + secondEvidence.size - sharedEvidence.length;
  return {
    firstWorkId: first.id,
    firstWorkTitle: first.title,
    secondWorkId: second.id,
    secondWorkTitle: second.title,
    sharedCount: sharedEvidence.length,
    jaccard: sharedEvidence.length / unionCount,
    cosine:
      sharedEvidence.length /
      Math.sqrt(firstEvidence.size * secondEvidence.size),
    sharedEvidence,
  };
}
