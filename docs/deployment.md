# Cloudflare Workers deployment

EvidenceGraph deploys as a Cloudflare Worker with static assets. The Next.js
workspace is exported to `apps/web/out`; the Worker in `worker/index.ts` handles
the same-origin `/api/*` proxy routes. The demo can run without Axum,
PostgreSQL, D1, or KV. The optional indexed API must be hosted separately.

The `assets` configuration in [`wrangler.jsonc`](../wrangler.jsonc) serves
matching static files directly and runs the Worker first for `/api/*`. Static
asset delivery and Worker execution have different usage accounting; API calls
invoke the Worker. Check Cloudflare's current [Workers Static Assets billing and
limits](https://developers.cloudflare.com/workers/static-assets/billing-and-limitations/)
before enabling the demo for high traffic.

## Connect the repository

In the Cloudflare dashboard, open **Workers & Pages**, create a Worker from a
Git repository, connect GitHub, and select this repository. To connect an
existing Worker instead, open its **Settings → Builds** and choose **Connect**.
Cloudflare documents these flows in [Workers Builds configuration](https://developers.cloudflare.com/workers/ci-cd/builds/configuration/).

Configure the build from the repository root:

| Setting           | Value                                                 |
| ----------------- | ----------------------------------------------------- |
| Root directory    | `/`                                                   |
| Production branch | `main` (or the repository's chosen production branch) |
| Build command     | `pnpm install --frozen-lockfile && pnpm build`        |
| Deploy command    | `pnpm exec wrangler deploy`                           |
| Preview command   | `pnpm exec wrangler preview`                          |

The build command exports the web app before Wrangler deploys it. Keep the
Cloudflare Worker name aligned with the `name` value in `wrangler.jsonc`
(`evidence-graph`). If you rename the Worker, update the configuration in the
same change. A connected repository deploys commits to its production branch;
enable preview builds under **Settings → Builds → Branch control** to publish
non-production branches as previews. Preview deployments use separate runtime
settings, so configure any required secrets for previews there as well. See
[Workers Build branches](https://developers.cloudflare.com/workers/ci-cd/builds/build-branches/).

## Configure runtime variables

The Worker can query OpenAlex without credentials for light use. Public no-key
requests share a small provider quota and can receive HTTP 429 responses. For a
hosted demo, add `OPENALEX_API_KEY` as a **Worker runtime secret** in the
Cloudflare dashboard under **Settings → Variables and Secrets**. Do not add it
as a build variable or commit it to the repository. The Worker attaches the
secret to server-side OpenAlex requests and does not send it to browsers. See
[OpenAlex API authentication](https://help.openalex.org/api/authentication/).

Optional runtime settings:

| Setting                 | Type     | Purpose                                                                                                                            |
| ----------------------- | -------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `OPENALEX_API_KEY`      | Secret   | Authenticates Worker requests to OpenAlex and helps avoid the shared anonymous quota.                                              |
| `OPENALEX_MAILTO`       | Variable | Supplies a contact address to OpenAlex requests.                                                                                   |
| `EVIDENCEGRAPH_API_URL` | Variable | Base URL for an optional, externally hosted Axum API. The Worker tries it first and falls back to OpenAlex when it is unavailable. |

Keep non-secret runtime variables such as `OPENALEX_MAILTO` and
`EVIDENCEGRAPH_API_URL` under `vars` in `wrangler.jsonc`, which is the runtime
configuration source for this repository. If you manage those values only in
the dashboard, enable Wrangler's `keep_vars` setting or the next deploy can
remove variables that are absent from the repository configuration. A Workers
Build variable is available to build commands; it does not create a runtime
binding. See Cloudflare's [environment variable and configuration guidance](https://developers.cloudflare.com/workers/ci-cd/builds/configuration/#environment-variables).

The live demo does not require `EVIDENCEGRAPH_API_URL`. If you set it, use a
reachable API URL and account for that service's deployment, availability, and
access controls separately.

## Expose the optional Axum API

The API defaults to allowing browser requests only from
`http://localhost:3000`. Set `WEB_ORIGIN` to one exact `http://` or `https://`
origin for the deployed web app; wildcard origins, credentials, paths, queries,
and fragments are rejected at startup. Keep the API behind a TLS-terminating
reverse proxy or managed gateway, restrict network access to that proxy where
possible, and set the proxy's own request and connection limits. The in-process
limit is 120 requests per peer IP per 60-second window, so clients behind one proxy share
a bucket; forwarded IP headers are deliberately not trusted. Multiple API
replicas have independent counters. The API exposes only read-only health,
search, and one-hop relationship routes. It has no ingestion or administration
routes, HTML rendering, outbound URL fetch feature, or server-backed workspace
write routes. JSON values are rendered by the web application; keep framework
escaping enabled and do not insert record text into raw HTML.

Search pages are capped at 50 works, relationship pages at 50 works with an
offset capped at 10,000, URIs at 2048 bytes, request bodies at 1 KiB, and each
request at 12 seconds. These are configuration-safe defaults for the current
read-only API surface, not a claim of protection against volumetric denial of
service. Apply gateway-level rate limits and payload controls before exposing
the service to untrusted traffic. Provide database URLs through the runtime
environment and keep them out of logs and source control. Client error
responses use fixed messages; operational logs should remain restricted to
the service operator.

## Verify locally and deploy manually

From the repository root:

```bash
pnpm install --frozen-lockfile
pnpm build
pnpm preview
```

`pnpm preview` rebuilds the static workspace and starts Wrangler locally. Try a
search and confirm `/api/search` and `/api/relationships` are served by the
Worker. If you need optional local runtime values, copy `.dev.vars.example` to
`.dev.vars` before starting preview; do not commit `.dev.vars`. To deploy
manually after authenticating Wrangler with your Cloudflare account, run:

```bash
pnpm deploy
```

The `deploy` script builds the static app and runs `wrangler deploy`. For normal
continuous deployment, push to the configured production branch and check the
build log in **Workers & Pages → your Worker → Builds**.

## Troubleshooting

- **Worker name mismatch:** Check that the dashboard Worker and `wrangler.jsonc`
  both use `evidence-graph`.
- **Missing assets or 404s:** Confirm the build command completed and generated
  `apps/web/out`, which is the configured asset directory.
- **HTTP 429 from OpenAlex:** Confirm `OPENALEX_API_KEY` is present as a runtime
  secret on the production Worker. Add it separately to preview runtime
  settings when testing preview deployments.
- **Indexed mode unavailable:** `EVIDENCEGRAPH_API_URL` must point to a reachable
  deployment of the Axum API. Without it, the Worker uses live OpenAlex; no
  database is provisioned by this deployment.
- **Preview does not update production:** Preview builds are branch-specific.
  Check the production branch and preview build settings under **Settings →
  Builds → Branch control**.

For details on the Worker asset routing options, see the [Wrangler assets
configuration](https://developers.cloudflare.com/workers/wrangler/configuration/#assets)
and [static asset routing](https://developers.cloudflare.com/workers/static-assets/routing/worker-script/)
documentation.
