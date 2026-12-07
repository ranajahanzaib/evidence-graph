# Accessibility and responsive workflow checks

The web workspace includes a keyboard skip link, visible keyboard focus, keyboard-operable result and chart selections, and a reduced-motion override for smooth scrolling. Each research chart has an expandable data table; the citation graph also offers a selectable publication table. The citation path view uses labeled publication and limit controls and presents the lineage as an ordered list. Community and flow tables expose the inferred groups, source classifications, and underlying citation edges; publication buttons select the corresponding record. These alternatives keep the underlying publication and relationship data available without relying on visual chart marks. Citation links remain explicitly labeled as observed links among the returned works.

## Repeatable checks

Run the production-build accessibility suite from the repository root:

```sh
pnpm --filter web build
pnpm --filter web exec playwright install chromium
pnpm --filter web test:a11y
```

The Playwright suite uses a fixed, local API fixture and axe-core WCAG 2.0, 2.1, and 2.2 A/AA rules. The fixture is a projection of four actual [OpenAlex Works API](https://api.openalex.org/works) records retrieved on 2026-12-07; OpenAlex data is released under [CC0 1.0](https://help.openalex.org/data/licenses/). It retains OpenAlex work and author IDs. Only verified reference IDs needed by the fixture checks are included, and omitted references are outside the fixture rather than evidence that no relationship exists.

The suite checks the initial workspace, search results, keyboard selection, filters, inspector, theme toggle, reduced-motion preference, and its scripted chart-mode sequence. Viewport and overflow checks run at 390, 768, 1024, 1440, and 1920 CSS pixels. CI runs the same suite after building the web app.

## Scope and exceptions

The suite covers automated accessibility rules and deterministic keyboard interactions; it does not replace manual screen-reader testing. The current workspace contains no dialogs, so dialog focus trapping and restoration are not applicable. Any future dialog should add keyboard and focus assertions when introduced.
