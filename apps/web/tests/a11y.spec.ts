import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import openAlexFixture from "./fixtures/openalex-works.json";
import { deriveCitationRelationshipMetrics } from "../src/app/relationship-metrics";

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

async function loadWorkspace(page: Page) {
  await page.route("**/api/search**", async (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        source: openAlexFixture.provenance.source,
        retrievedAt: openAlexFixture.provenance.retrievedAt,
        datasetReleaseId: null,
        total: works.length,
        works,
      }),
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
    }),
  ).toBeVisible();
}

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
