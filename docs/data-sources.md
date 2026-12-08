# Data sources and licensing

## OpenAlex Works API

The current integration uses the OpenAlex Works API for searchable metadata, publication identifiers, authorship names, topics, Open Access flags, retraction flags, provider citation counts, and `referenced_works` IDs. The pipeline requests only selected fields, stores the raw response pages, and records acquisition timestamps and SHA-256 checksums in a manifest.

Basic one-page search can run without a key, but anonymous API calls share a small daily quota by source IP and can return HTTP 429, especially from a public Worker whose outbound IP is shared. Configure a free OpenAlex API key as the Cloudflare Worker secret `OPENALEX_API_KEY` for the hosted preview; the Worker does not expose it to browsers. OpenAlex currently limits `per_page` to 100, and cursor pagination beyond the first page requires an API key. The acquisition command refuses a multi-page run without a key rather than silently returning an incomplete subset. See [OpenAlex authentication and rate limits](https://help.openalex.org/api/authentication/) and [Works endpoint](https://help.openalex.org/data/works/).

OpenAlex data is released under CC0 according to [OpenAlex's data description](https://help.openalex.org/data/how-its-built/). `open_access.is_oa` is metadata and does not mean every linked full-text copy is free to redistribute. This project does not download or store paper full text.

## Semantic Scholar Academic Graph

The optional adapter uses Semantic Scholar's Academic Graph API to acquire
search results and their provider-reported references and citations, including
contexts, intents, and influential indicators when available. These are
provider observations; citation intent does not establish agreement or
correctness. API responses do not include per-record license information, so
the manifest reports that limitation. API keys are sent in a request header
and are never written to acquisition files. Public endpoints can be throttled;
the adapter honors retry delays and supports resumable, bounded searches. The
paper search endpoint returns at most 1,000 relevance-ranked results.

Passages are not displayable by default. The acquisition and dataset import
commands require the explicit `--permit-context-display` option to record that
the operator verified the applicable terms permit showing provider passages.
Database queries filter out all context rows without that permission flag.

Semantic Scholar also offers a monthly Academic Graph dataset through a
separate access flow. The pipeline accepts an authorized JSONL artifact and
its release identifier; it does not fetch or redistribute gated data. Check
the provider's current [API documentation](https://api.semanticscholar.org/api-docs/),
[dataset information](https://webflow.semanticscholar.org/faq/open-data), and
terms for current access and reuse conditions.

## peS2o V3

The optional `pes2o-v3` pipeline command reads the observed V3 JSON-lines
records from one `.zst` train shard at a time. The record `source` distinguishes
`pes2o/s2ag` title-and-abstract text from `pes2o/s2orc` full-text material; the
adapter preserves the source ID, V3 variant, acquisition and creation dates,
metadata, raw text, and repository revision. The source does not provide a
complete reference list, so this integration creates no citation records.

The Hugging Face dataset card declares ODC-BY at the dataset level. The V3
records do not provide an individual document license field in the observed
schema. The pipeline preserves a per-document license if a record supplies
one; otherwise it records that the value was not provided. This dataset-level
note does not replace source-specific rights review. The peS2o corpus is large:
the selection command downloads and verifies a whole compressed shard before
normalizing a bounded record selection. See the [peS2o V3 files](https://huggingface.co/datasets/allenai/peS2o/tree/main/data/v3), [dataset card](https://huggingface.co/datasets/allenai/peS2o), and [dataset repository](https://github.com/allenai/peS2o).

## Provenance

Each acquisition manifest stores its release ID, query, acquisition times, page paths and checksums, counts, licensing note, and completeness state. Database publication copies the manifest and a publication-quality report into `dataset_releases`. Provider citation counts are stored separately from observed, indexed citation edges.

## Optional metadata adapters

The `metadata-lookup` command retrieves one provider record by a source-native
identifier and writes `observation.json` plus a checksummed `manifest.json`.
Each observation retains the provider, source record ID, input identifier,
retrieval time, provider-specific fields, and a rights note. It does not merge
claims into another provider's work record. A missing record and a failed
request have distinct statuses; a failed or malformed response does not erase
any existing metadata.

| Provider | Input | Configuration | Preserved provider observations |
| --- | --- | --- | --- |
| Crossref | DOI | Optional `CROSSREF_MAILTO` | Titles, authors and deposited ORCID/ROR IDs, publication year, venue, publisher, type, and license links |
| DataCite | DOI | Public API; metadata is CC0 | Titles, creators, year, publisher, resource types, rights, dates, and related identifiers |
| PubMed | PMID | Optional `NCBI_API_KEY` and `NCBI_EMAIL` | Bibliographic title/date, journal, authors, DOI/PMC identifiers, and pagination details |
| ORCID | ORCID iD | `ORCID_CLIENT_ID` and `ORCID_CLIENT_SECRET` | Public name, biography, employment summaries, and work summaries |
| ROR | ROR ID | Public API | Organization names, types, status, locations, links, domains, and related identifiers |
| Unpaywall | DOI | Required `UNPAYWALL_EMAIL` | Open-access status and location records, including source-reported license values |

Providers are selected independently by passing one `--provider` per
invocation. The adapters apply bounded retries to transient failures, honor
`Retry-After`, use a configurable request delay, and keep credentials out of
the artifact and error text. Credentials belong in the environment; the
Unpaywall email is required by its API. A provider's license or open-access
field applies only to the described record or location. It does not establish
rights to other copies or full text. ORCID retrieval includes public data only
and remains subject to ORCID Public API terms; NCBI bibliographic metadata does
not imply rights in linked abstracts or full text. See current provider
guidance for [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/),
[DataCite](https://support.datacite.org/docs/rest-api),
[NCBI E-utilities](https://eutilities.github.io/site/Quick_Start/eu_quick/),
[ORCID](https://info.orcid.org/documentation/api-tutorials/api-tutorial-read-data-on-a-record/),
[ROR](https://ror.readme.io/docs/rest-api), and
[Unpaywall](https://unpaywall.org/api).

Pacing honors the documented PubMed ceiling of three requests per second
without an API key (ten per second with a key) and Unpaywall's 100,000-call
daily limit. Other providers honor `Retry-After` and the configured delay.

For an ORCID lookup, provide `ORCID_CLIENT_ID` and `ORCID_CLIENT_SECRET` in the
environment. For Unpaywall, provide `UNPAYWALL_EMAIL`. PubMed can use
`NCBI_API_KEY` for its higher authenticated request allowance and `NCBI_EMAIL`
for contact information. A representative command is:

```bash
uv run --project pipelines evidencegraph-pipeline metadata-lookup \
  --provider ror --identifier 01ggx4157 \
  --output data/raw/metadata/ror-example
```
