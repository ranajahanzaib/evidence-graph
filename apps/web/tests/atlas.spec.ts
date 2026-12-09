import { expect, test } from "@playwright/test";

const projection = {
  id: "a".repeat(64),
  datasetReleaseId: "atlas-release-2026",
  embeddingSpaceId: "b".repeat(64),
  modelId: "allenai/specter2_base",
  modelRevision: "c".repeat(40),
  adapterId: "allenai/specter2",
  adapterRevision: "d".repeat(40),
  representation: "last_hidden_state[:,0,:]",
  preprocessing: { maxTokens: 512 },
  dimension: 768,
  modelLicense: "Apache-2.0",
  method: "pca",
  parameters: { seed: 42, maxPoints: 5000 },
  generatedAt: "2026-12-09T00:00:00.000Z",
  availableEmbeddings: 2,
  projectedEmbeddings: 2,
  releaseWorkCount: 3,
  missingEmbeddingCount: 1,
  coverage: 2 / 3,
};

test("semantic atlas filters points and links to observed citation neighborhoods", async ({ page }) => {
  await page.route("**/api/atlas**", (route) => route.fulfill({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify({
      available: true,
      generatedAt: "2026-12-09T00:00:00.000Z",
      projection,
      projections: [projection],
      sourceTopics: ["Computer science"],
      returnedPoints: 1,
      points: [{
        workId: "atlas-work-1",
        title: "Atlas fixture work",
        doi: "10.1234/atlas.fixture",
        year: 2024,
        type: "article",
        sourceTopics: ["Computer science"],
        x: 0.1,
        y: 0.9,
      }],
    }),
  }));
  await page.goto("/atlas.html");

  await expect(page.getByRole("heading", { name: "Semantic atlas" })).toBeVisible();
  await expect(page.getByText("2 projected / 2 embedded")).toBeVisible();
  await page.getByRole("button", { name: "Atlas fixture work, 2024, source topic Computer science" }).click();
  await expect(page.getByRole("heading", { name: "Atlas fixture work" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Open reference neighborhood" })).toHaveAttribute(
    "href",
    "/paper/atlas-work-1?tab=References",
  );

  const filteredRequest = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return url.pathname === "/api/atlas" && url.searchParams.get("q") === "citation graph";
  });
  await page.getByLabel("Search works").fill("citation graph");
  await page.locator("label").filter({ hasText: /^Source topic/ }).locator("select").selectOption("Computer science");
  await page.getByRole("button", { name: "Apply filters" }).click();
  const request = await filteredRequest;
  expect(new URL(request.url()).searchParams.get("topic")).toBe("Computer science");
});
