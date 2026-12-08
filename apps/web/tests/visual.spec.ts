import { expect, test } from "@playwright/test";

test.describe("visual regression @visual", () => {
  test.use({ colorScheme: "light", reducedMotion: "reduce", timezoneId: "UTC" });

  test("workspace landing view matches its visual baseline", async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "Follow the evidence." })).toBeVisible();
    await expect(page).toHaveScreenshot("workspace-landing.png", {
      animations: "disabled",
      caret: "hide",
      fullPage: true,
      maxDiffPixelRatio: 0.035,
    });
  });

  test("release observatory matches its visual baseline", async ({ page }) => {
    await page.route("**/api/observatory**", (route) => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        generatedAt: "2026-12-08T00:00:00.000Z",
        available: true,
        release: { id: "visual-release", source: "OpenAlex", sourceRelease: "api-2026", retrievedAt: "2026-12-07T00:00:00.000Z", publishedAt: "2026-12-08T00:00:00.000Z" },
        releases: [{ id: "visual-release", source: "OpenAlex", sourceRelease: "api-2026", retrievedAt: "2026-12-07T00:00:00.000Z", publishedAt: "2026-12-08T00:00:00.000Z" }],
        counts: { works: 12, citationEdges: 8, unresolvedReferences: 2, citationContextObservations: 0 },
        fieldCoverage: [{ field: "Abstract", observed: 9, missing: 3, scope: 12 }],
        byYear: [{ value: "2020", works: 12, fields: { works: 12 } }],
        byPublicationType: [{ value: "article", works: 12, fields: { works: 12 } }],
        providerCoverage: [{ provider: "OpenAlex", identifiers: 12 }],
        metadataProviderCoverage: { status: "unavailable", reason: "Field-level provider provenance is not recorded." },
        identityResolution: [{ status: "resolved", identifiers: 12 }],
        validation: { recordsReceived: 12, recordsNormalized: 12, recordsQuarantined: 0, publishReport: { citation_edges_inserted: 8 } },
        licensing: { dataLicense: "CC0", sourceRelease: "api-2026" },
        embeddings: { status: "unavailable", reason: "No versioned embedding store." },
      }),
    }));
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto("/observatory.html");
    await expect(page.getByRole("heading", { name: "Corpus observatory" })).toBeVisible();
    await expect(page.locator(".observatory-content")).toHaveScreenshot("release-observatory.png", {
      animations: "disabled",
      caret: "hide",
      maxDiffPixelRatio: 0.035,
    });
  });
});
