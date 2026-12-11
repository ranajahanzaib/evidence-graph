import AxeBuilder from "@axe-core/playwright";
import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import openAlexFixture from "./fixtures/openalex-works.json";
import { deriveCitationRelationshipMetrics } from "../src/app/relationship-metrics";
import { deriveGraphAnalytics } from "../src/app/graph-analytics";

const works = openAlexFixture.records;

test("co-citation and bibliographic coupling use separate source evidence", () => {
  const { coCitation, bibliographicCoupling } =
    deriveCitationRelationshipMetrics(works);
  const bert = "https://openalex.org/W2963341956";
  const sentenceBert = "https://openalex.org/W2971193649";
  const coCitationPair = coCitation.find(
    (pair) =>
      pair.firstWorkId === bert && pair.secondWorkId === sentenceBert,
  );
  const couplingPair = bibliographicCoupling.find(
    (pair) =>
      pair.firstWorkId === bert && pair.secondWorkId === sentenceBert,
  );

  expect(coCitationPair?.sharedEvidence).toEqual([
    "https://openalex.org/W4385474529",
  ]);
  expect(coCitationPair?.sharedCount).toBe(1);
  expect(couplingPair?.sharedEvidence).toEqual([
    "https://openalex.org/W1486649854",
  ]);
  expect(couplingPair?.sharedCount).toBe(1);
  expect(couplingPair?.jaccard).toBe(0.5);
  expect(couplingPair?.cosine).toBeCloseTo(1 / Math.sqrt(2));
});

type CitationContextFixture = {
  source: string;
  retrievedAt: string;
  datasetReleaseId: string | null;
  total: number;
  contexts: Array<{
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
  }>;
};

async function loadWorkspace(
  page: Page,
  citationContextResponse: CitationContextFixture = {
    source: "unavailable",
    retrievedAt: new Date(0).toISOString(),
    datasetReleaseId: null,
    total: 0,
    contexts: [],
  },
  searchWorks = works,
  datasetReleaseId: string | null = null,
) {
  await page.route("**/api/search**", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        source: openAlexFixture.provenance.source,
        retrievedAt: openAlexFixture.provenance.retrievedAt,
        datasetReleaseId,
        total: searchWorks.length,
        works: searchWorks,
      }),
    }),
  );
  await page.route("**/api/citation-contexts**", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(citationContextResponse),
    }),
  );
  await page.goto("/");
  await page
    .getByRole("textbox", { name: "Search papers, topics, authors, or DOI" })
    .fill("transformer models");
  await page.getByRole("button", { name: /Explore/ }).click();
  await expect(
    page.getByRole("heading", { name: /Results for/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", {
      name: /Attention Is All You Need/,
    }).first(),
  ).toBeVisible();
}

test("graph metrics are calculated in a worker and match the loaded scope", async ({ page }) => {
  await loadWorkspace(page, undefined, works, "fixture-release");
  const expected = deriveGraphAnalytics(works);
  await page
    .getByRole("group", { name: "Research visualizations" })
    .getByRole("button", { name: "Graph metrics", exact: true })
    .click();

  await expect(page.getByRole("heading", { name: "Indexed graph metrics" })).toBeVisible();
  await expect(page.locator(".graph-analytics-cards article").first().locator("strong"))
    .toHaveText(String(expected.nodeCount));
  await expect(page.locator(".graph-analytics-cards article").nth(1).locator("strong"))
    .toHaveText(String(expected.edgeCount));
});

test("graph metrics show an unavailable state when the worker cannot start", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, "Worker", {
      configurable: true,
      value: class {
        constructor() {
          throw new Error("worker disabled for test");
        }
      },
    });
  });
  await loadWorkspace(page, undefined, works, "fixture-release");
  await page
    .getByRole("group", { name: "Research visualizations" })
    .getByRole("button", { name: "Graph metrics", exact: true })
    .click();

  await expect(page.getByText("Graph metrics are unavailable because the calculation worker could not start.")).toBeVisible();
});

async function interceptPendingRelationshipExpansion(page: Page) {
  let requestStarted!: () => void;
  let releaseResponse!: () => void;
  let requestWasAborted = false;
  const started = new Promise<void>((resolve) => {
    requestStarted = resolve;
  });
  const responseGate = new Promise<void>((resolve) => {
    releaseResponse = resolve;
  });
  page.on("requestfailed", (request) => {
    if (new URL(request.url()).pathname === "/api/relationships") {
      requestWasAborted = true;
    }
  });
  await page.route("**/api/relationships**", async (route) => {
    requestStarted();
    await responseGate;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        source: "EvidenceGraph indexed release",
        retrievedAt: "2026-12-11T00:00:00Z",
        datasetReleaseId: "fixture-release",
        total: 1,
        works: [{ ...works[2], id: "expanded-work", title: "Expanded Fixture Work" }],
      }),
    }).catch(() => undefined);
  });
  return { started, releaseResponse: () => releaseResponse(), wasAborted: () => requestWasAborted };
}

test("citation context inspector renders provider text as inert text with provenance", async ({ page }) => {
  const hostileText = '<img src=x onerror="alert(1)"> source passage';
  await loadWorkspace(page, {
    source: "EvidenceGraph indexed release",
    retrievedAt: "2026-01-01T00:00:00Z",
    datasetReleaseId: "fixture-release",
    total: 1,
    contexts: [{
      citing_work_id: works[0].id,
      cited_work_id: works[1].id,
      provider: "Fixture Provider",
      source_record_id: "fixture-record",
      context_text: hostileText,
      citation_intent: "background",
      influential: false,
      source_release: "fixture-release",
      license_note: "Fixture permission",
      retrieved_at: "2026-01-01T00:00:00Z",
    }],
  });
  await expect(page.getByText(hostileText, { exact: true })).toBeVisible();
  await expect(page.locator(".citation-context-card img")).toHaveCount(0);
  await expect(page.getByText("Intent does not establish agreement or correctness.")).toBeVisible();
  await expect(page.getByText("Fixture Provider")).toBeVisible();
});

async function expectAccessible(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  expect(
    results.violations.map(({ id, impact, help, nodes }) => ({
      id,
      impact,
      help,
      elements: nodes.map((node) => node.target),
    })),
  ).toEqual([]);
}

test("initial workspace and reduced-motion preference are accessible", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expectAccessible(page);
  await expect(page.locator("html")).toHaveCSS("scroll-behavior", "auto");
});

for (const width of [390, 768, 1024, 1440, 1920]) {
  test(`workspace is accessible and fits ${width}px viewport`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 1000 });
    await loadWorkspace(page);
    const dimensions = await page.evaluate(() => ({
      viewport: document.documentElement.clientWidth,
      document: document.documentElement.scrollWidth,
      body: document.body.scrollWidth,
    }));
    expect(
      dimensions.document,
      `document width: ${JSON.stringify(dimensions)}`,
    ).toBeLessThanOrEqual(width);
    expect(
      dimensions.body,
      `body width: ${JSON.stringify(dimensions)}`,
    ).toBeLessThanOrEqual(width);
    await expectAccessible(page);
  });
}

test("chart modes, keyboard selection, filters, inspector, and theme are accessible", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await loadWorkspace(page);

  for (const mode of [
    "Network",
    "Timeline",
    "Venue flows",
    "Evidence graph",
    "Author · topic · venue",
    "Text map",
    "Citations",
    "Shared relationships",
  ]) {
    await page
      .getByRole("group", { name: "Research visualizations" })
      .getByRole("button", { name: mode, exact: true })
      .click();
    await expectAccessible(page);
  }

  await expect(
    page.getByRole("heading", { name: "Observed co-citation" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Bibliographic coupling" }),
  ).toBeVisible();

  await page
    .getByRole("group", { name: "Research visualizations" })
    .getByRole("button", { name: "Evidence graph", exact: true })
    .click();
  const chartWork = page.getByRole("button", {
    name: /Select BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding/,
  });
  await chartWork.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", {
      name: "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding",
    }),
  ).toBeVisible();

  await page.getByRole("button", { name: "Show result filters" }).click();
  await page.getByLabel("From year").fill("2019");
  await expect(page.getByText("3 of 4 returned works")).toBeVisible();
  await expectAccessible(page);

  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expectAccessible(page);
});

test("keyboard users can skip to the workspace and activate a result", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1024, height: 900 });
  await page.goto("/");
  await page.keyboard.press("Tab");
  await expect(
    page.getByRole("link", { name: "Skip to workspace" }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("#workspace-content")).toBeFocused();

  await loadWorkspace(page);
  const result = page.locator("#results").getByRole("button", {
    name: /Sentence-BERT: Sentence Embeddings using Siamese BERT-Networks/,
  });
  await result.focus();
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", {
      name: "Sentence-BERT: Sentence Embeddings using Siamese BERT-Networks",
    }),
  ).toBeVisible();
});

test("corpus observatory labels release scope, missing metadata, and exports its report", async ({ page }) => {
  await page.route("**/api/observatory**", async (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      generatedAt: "2026-12-08T00:00:00Z",
      available: true,
      release: { id: "release-1", source: "Fixture Provider", sourceRelease: "fixture-2026", retrievedAt: "2026-12-07T00:00:00Z", publishedAt: "2026-12-08T00:00:00Z" },
      releases: [{ id: "release-1", source: "Fixture Provider", sourceRelease: "fixture-2026", retrievedAt: "2026-12-07T00:00:00Z", publishedAt: "2026-12-08T00:00:00Z" }],
      counts: { works: 2, citationEdges: 0, unresolvedReferences: 0, citationContextObservations: 0 },
      fieldCoverage: [{ field: "Abstract", observed: 1, missing: 1, scope: 2 }],
      byYear: [], byPublicationType: [], providerCoverage: [{ provider: "Fixture Provider", identifiers: 2 }],
      metadataProviderCoverage: { status: "unavailable", reason: "Field level source provenance is not stored." },
      identityResolution: [{ status: "resolved", identifiers: 2 }],
      validation: { recordsReceived: 2, recordsNormalized: 2, recordsQuarantined: 0, publishReport: { works_upserted: 2 } },
      licensing: { dataLicense: "Fixture license", sourceRelease: "fixture-2026" },
      embeddings: { status: "unavailable", reason: "No versioned embedding store." },
    }),
  }));
  await page.goto("/observatory.html");
  await expect(page.getByRole("heading", { name: "Corpus observatory" })).toBeVisible();
  await expect(page.getByText("Counts describe this indexed release and do not estimate coverage of the full literature.")).toBeVisible();
  await expect(page.getByRole("row", { name: /Abstract.*1.*1.*2/ })).toBeVisible();
  await expect(page.getByText("Field level source provenance is not stored.")).toBeVisible();
  await expectAccessible(page);
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download quality report" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe("evidencegraph-quality-release-1.json");
});


test("publication profiles expose provider evidence, unresolved identifiers, and release coverage", async ({ page }) => {
  const html = await readFile("out/index.html", "utf8");
  await page.route("**/paper/**", (route) => route.fulfill({ status: 200, contentType: "text/html", body: html }));
  await page.route("**/api/work?*", (route) => route.fulfill({
    status: 200, contentType: "application/json",
    body: JSON.stringify({ source: "OpenAlex", retrievedAt: "2026-12-08T00:00:00Z", datasetReleaseId: "release-a", publication: {
      id: "https://openalex.org/W123", sourceId: "https://openalex.org/W123", doi: null, title: "Evidence Fixture Work", year: 2021, publicationDate: null, type: "article", providerCitedByCount: 4, authors: [], topics: [], venue: null, openAccess: null, retracted: null, referencedWorks: [], abstract: null, identifiers: [{ provider: "OpenAlex", value: "https://openalex.org/W123" }],
    } }),
  }));
  await page.route("**/api/relationships?*", (route) => route.fulfill({
    status: 200, contentType: "application/json",
    body: JSON.stringify({ source: "EvidenceGraph indexed release", retrievedAt: "2026-12-08T00:00:00Z", datasetReleaseId: "release-a", total: 1, works: [{ id: "target-1", title: "Cited Fixture Work", year: 2019, doi: null }] }),
  }));
  await page.route("**/api/citation-evidence?*", (route) => {
    const direction = new URL(route.request().url()).searchParams.get("direction");
    return route.fulfill({
      status: 200, contentType: "application/json",
      body: JSON.stringify({
        source: "EvidenceGraph indexed corpus", retrievedAt: "2026-12-08T00:00:00Z", datasetReleaseId: null, workId: "https://openalex.org/W123", direction, total: 1,
        edges: [{ citing_work_id: "https://openalex.org/W123", cited_work_id: "target-1", evidence: [{ provider: "OpenAlex", source_release: "release-a", source_record_id: null, influential: null }, { provider: "Semantic Scholar", source_release: "release-b", source_record_id: "S2:record", influential: true }] }],
        unresolvedTotal: direction === "references" ? 1 : 0, unresolvedReferences: direction === "references" ? [{ provider: "Semantic Scholar", external_identifier: "S2:unresolved", source_release: "release-b", reason: "target_not_in_indexed_works", discovered_at: "2026-12-08T00:00:00Z" }] : [],
        sourceCoverage: [{ release_id: "release-a", source: "OpenAlex", source_release: "api snapshot", retrieved_at: "2026-12-08T00:00:00Z", citation_edges: 1, unresolved_references: 0, report: { referencesSeen: 0, duplicateReferencesInSource: null } }],
      }),
    });
  });
  await page.goto("/paper/https%3A%2F%2Fopenalex.org%2FW123");
  await expect(page.getByRole("heading", { name: "Evidence Fixture Work" })).toBeVisible();
  await page.getByRole("button", { name: "Citation evidence" }).click();
  await expect(page.getByText("Semantic Scholar · release release-b · record S2:record · provider marked influential").first()).toBeVisible();
  await expect(page.getByText("S2:unresolved", { exact: true })).toBeVisible();
  await page.getByText("Published source-release coverage").first().click();
  await expect(page.getByText("duplicateReferencesInSource: Not recorded by this release").first()).toBeVisible();
  await expectAccessible(page);
});

test("search sends a references expansion request for the selected work", async ({ page }) => {
  const requestedUrls: string[] = [];
  await page.route("**/api/relationships**", async (route) => {
    requestedUrls.push(route.request().url());
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        source: "OpenAlex",
        retrievedAt: "2026-12-08T00:00:00Z",
        datasetReleaseId: null,
        total: 8,
        works: [{ ...works[2], id: "expanded-work", title: "Expanded Fixture Work" }],
      }),
    });
  });
  await loadWorkspace(page, undefined, [works[1], works[0], works[2], works[3]]);
  const relationshipResponse = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/api/relationships",
  );
  await page.getByRole("button", { name: /Expand references/ }).click();
  await relationshipResponse;
  await expect.poll(() => requestedUrls.length).toBe(1);
  expect(requestedUrls).toHaveLength(1);
  const requestedUrl = new URL(requestedUrls[0]);
  expect(requestedUrl.searchParams.get("direction")).toBe("references");
  expect(requestedUrl.searchParams.get("workId")).toBe(works[1].id);
  await expect(page.getByRole("button", { name: /Loaded references · 1 of 8/ })).toBeVisible();
  await expect(page.getByText(/Indexed page:/)).toHaveCount(0);
});

test("indexed relationship page counts and ordering are shown distinctly", async ({ page }) => {
  await page.route("**/api/relationships**", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      source: "EvidenceGraph indexed release",
      retrievedAt: "2026-12-08T00:00:00Z",
      datasetReleaseId: "fixture-release",
      total: 8,
      availableCount: 8,
      returnedCount: 1,
      selectionStrategy: "work_id_ascending",
      works: [{ ...works[2], id: "expanded-work", title: "Expanded Fixture Work" }],
    }),
  }));
  await loadWorkspace(page, undefined, [works[1], works[0], works[2], works[3]]);
  const relationshipResponse = page.waitForResponse((response) =>
    new URL(response.url()).pathname === "/api/relationships",
  );
  await page.getByRole("button", { name: /Expand references/ }).click();
  const receivedResponse = await relationshipResponse;
  expect(receivedResponse.status()).toBe(200);
  const pageMetadata = page.locator(".expansion-action p").filter({ hasText: "Indexed page:" });
  await expect(pageMetadata).toContainText(
    /Indexed page:\s*1 work returned from 8 available relationships\. Selection order: ascending work ID\./,
  );
});

test("relationship expansion can be cancelled without adding works or reporting an error", async ({ page }) => {
  const pending = await interceptPendingRelationshipExpansion(page);
  await loadWorkspace(page, undefined, [works[1], works[0], works[2], works[3]]);
  await page.getByRole("button", { name: /Expand references/ }).click();
  await pending.started;
  await page.getByRole("button", { name: "Cancel relationship expansion" }).click();
  await expect.poll(pending.wasAborted).toBe(true);
  pending.releaseResponse();
  await expect(page.getByRole("button", { name: "Cancel relationship expansion" })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
  await expect(page.getByText("Expanded Fixture Work")).toHaveCount(0);
});

test("changing the selected work cancels expansion and discards its response", async ({ page }) => {
  const pending = await interceptPendingRelationshipExpansion(page);
  await loadWorkspace(page, undefined, [works[1], works[0], works[2], works[3]]);
  await page.getByRole("button", { name: /Expand references/ }).click();
  await pending.started;
  await page.getByRole("button", { name: new RegExp(works[0].title) }).first().click();
  await expect.poll(pending.wasAborted).toBe(true);
  pending.releaseResponse();
  await expect(page.getByRole("heading", { name: works[0].title })).toBeVisible();
  await expect(page.getByText("Expanded Fixture Work")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);
});

test("comparison and graph export retain the selected works and provenance", async ({ page }) => {
  await loadWorkspace(page);
  const visualizations = page.getByRole("group", { name: "Research visualizations" });
  await visualizations.getByRole("button", { name: "Compare works", exact: true }).click();
  const comparisonChecks = page.getByRole("checkbox");
  await comparisonChecks.nth(0).check();
  await comparisonChecks.nth(1).check();
  await expect(page.getByRole("region", { name: "Publication metadata comparison" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Export JSON" })).toBeEnabled();

  await page.getByText("Export results", { exact: true }).click();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Graph JSON" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toBe("evidencegraph-graph.json");
  const filePath = await download.path();
  expect(filePath).not.toBeNull();
  if (filePath) {
    const exported = await readFile(filePath, "utf8");
    expect(exported).toContain("provenance");
    expect(exported).toContain("OpenAlex");
  }
});
