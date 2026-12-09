import { expect, test } from "@playwright/test";

import { deriveGraphAnalytics } from "../src/app/graph-analytics";
import { findShortestCitationPath } from "../src/app/citation-paths";

const directedFixture = [
  { id: "A", title: "A", year: 2023, referencedWorks: ["B", "B", "C", "A", "outside"] },
  { id: "B", title: "B", year: 2022, referencedWorks: ["C"] },
  { id: "C", title: "C", year: 2021, referencedWorks: [] },
  { id: "D", title: "D", year: null, referencedWorks: ["outside"] },
];

test("graph analytics keeps citation direction and bounds counts to loaded works", () => {
  const analytics = deriveGraphAnalytics(directedFixture);

  expect(analytics.nodeCount).toBe(4);
  expect(analytics.edgeCount).toBe(3);
  expect(analytics.weakComponentCount).toBe(2);
  expect(analytics.componentSizes).toEqual([3, 1]);
  expect(
    analytics.nodes
      .map(({ id, inDegree, outDegree }) => ({ id, inDegree, outDegree }))
      .sort((left, right) => left.id.localeCompare(right.id)),
  ).toEqual([
    { id: "A", inDegree: 0, outDegree: 2 },
    { id: "B", inDegree: 1, outDegree: 1 },
    { id: "C", inDegree: 2, outDegree: 0 },
    { id: "D", inDegree: 0, outDegree: 0 },
  ]);
});

test("citation paths reconstruct a deterministic shortest directed route", () => {
  const result = findShortestCitationPath(
    [
      { id: "A", referencedWorks: ["C", "B", "B", "A", "outside"] },
      { id: "B", referencedWorks: ["D"] },
      { id: "C", referencedWorks: ["D"] },
      { id: "D", referencedWorks: [] },
    ],
    "A",
    "D",
  );

  expect(result.status).toBe("found");
  expect(result.workIds).toEqual(["A", "B", "D"]);
  expect(result.exploredEdges).toBe(3);
  expect(result.exploredNodes).toBe(4);
});

test("cycles terminate and a disconnected loaded endpoint yields a complete in-scope result", () => {
  const result = findShortestCitationPath(
    [
      { id: "A", referencedWorks: ["B", "A", "outside"] },
      { id: "B", referencedWorks: ["A"] },
      { id: "C", referencedWorks: [] },
    ],
    "A",
    "C",
  );

  expect(result.status).toBe("not-found-complete");
  expect(result.workIds).toEqual([]);
  expect(result.exploredNodes).toBe(2);
});

test("an endpoint outside the loaded node set is reported only within that scope", () => {
  const result = findShortestCitationPath(
    [{ id: "A", referencedWorks: ["outside"] }],
    "A",
    "outside",
  );

  expect(result.status).toBe("not-found-complete");
  expect(result.exploredNodes).toBe(0);
  expect(result.exploredEdges).toBe(0);
});

test("depth and node budgets distinguish limited search from complete absence", () => {
  const works = [
    { id: "A", referencedWorks: ["B"] },
    { id: "B", referencedWorks: ["C"] },
    { id: "C", referencedWorks: [] },
  ];
  const depthLimited = findShortestCitationPath(works, "A", "C", {
    maxDepth: 1,
    maxNodes: 20,
    maxEdges: 20,
    maxTimeMs: 250,
  });
  const nodeLimited = findShortestCitationPath(works, "A", "C", {
    maxDepth: 6,
    maxNodes: 1,
    maxEdges: 20,
    maxTimeMs: 250,
  });

  expect(depthLimited.status).toBe("not-found-limited");
  expect(nodeLimited.status).toBe("not-found-limited");
});
