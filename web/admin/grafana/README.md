# Omi TV Business dashboard

The admin `/dashboard` page embeds the private Omi TV board in the Business org on `monitor.omi.me`. Dashboard provisioning is owned by `.github/workflows/grafana_dashboard_provisioning.yml`.

## Omi TV — Business dashboard

The board uses UID `omi-tv-v2` in the Business org and is served from
`monitor.omi.me`. `build_wall_dashboard.py` generates the checked-in artifact;
`.github/workflows/grafana_dashboard_provisioning.yml` provisions it to the
`business` folder. The admin page and TV kiosks mint short-lived Business embeds.

The admin-authenticated `/api/omi/stats/wall` returns the 22 contract IDs plus
explicit capture-week-1 and plan-prepay-cash lines. Definitions, UTC cutoffs,
primary/entry attribution and qualification come from `lib/qualified-activity.ts`.
A coalesced 15-minute in-process cache preserves source refresh stamps. Expired
and previous-UTC-day payloads (at most 24h old) are served while one refresh runs;
previous-day or failed-refresh payloads dim. A cold process returns loading cards
within five seconds and retains the computation with Next's `after()`. The board
polls every 30s, so results appear without a manual reload. All-source failure
cannot replace the last good payload; failed refreshes have a 30s retry cooldown.
A partial payload with exhausted transient queries is retried on the next poll,
rather than holding its nulls for 15 minutes. PostHog carries its upstream `last_refresh`, or the
execution completion time of our live HogQL aggregate when the API omits it.
A cached upstream result without a refresh receipt stays unknown. Payload-cache
reads never advance source refresh timestamps.
Production background progress requires instance-based CPU: the existing admin
Cloud Run deploy contract (`config/public-build-contract.json`, prod flags) pins
`--no-cpu-throttling`. Next's `after()` retains work but does not allocate host CPU.
Minimum instances remain zero, and caches remain disposable/per-instance; restarts
or new instances return loading cards again. The 30s poll discovers their results.
The change takes effect only through the normal authorized deployment.

It performs no Firestore cache writes. Bounded last-good reads are an explicit
wall-only exception to the general stale-data rule. Source timestamps never advance
on a cache read. Each PostHog query has classified, secret-safe failure telemetry
and bounded retries. Six-period cohort/established trends use two-period reads,
splitting time-limited pairs into single periods; MAU uses separate 30-day reads.
The 180-day lookback, denominator and observation windows remain unchanged. Counts use primary qualified platform; cohort rates use
entry platform and include the full denominator. Rates do not add across splits:
the split numerators and denominators do. Missing sources remain null.

### v3 presentation (same uid, same metric definitions)

The board keeps uid `omi-tv-v2` and file `dashboards/omi-tv-v2.json` (the private
provisioning allowlist and embed links depend on them); `build_wall_dashboard.py`
is its source. Five story columns read Growth → Activation → Retention → Revenue
→ Health. Each starts with one native **stat** panel (headline values) and a
one-row delta strip: the series API's prior-period change, in percentage points
for rates and relative % for counts and money (Grafana's native percent change is
relative only). Invisible tone markers in the text color it green/red; cost up is
red. Native charts below are chosen per question: stacked weekly bars for
platform composition and growth accounting, lines for rates, a W0–W8 cohort
retention `trend`, an L1–L7 power-user histogram, activation by first-week capture source, an MRR-by-plan
stack, Shopify weekly bars and a daily all-in cost stack against revenue. Titles say "users" in plain
English; definitions (qualified use, deduplicated persons, qualified vs any-event
MAU) live in panel descriptions. Platform hues
are fixed everywhere (macOS, Mobile, Other, MCP-only). Metrics with no defensible
source are listed in the compact **Coverage gaps** table, not drawn as empty
charts. The primary view fits 1920×1080 kiosk without scrolling; titles fit 1440.

Charts read the admin-authenticated `GET /api/omi/stats/wall/series/<name>`
(`headline`, `growth`, `activation`, `retention`, `revenue`, `health`;
`lib/wall-series.ts`). The series reuse the v2 snapshot and its definitions:

- The snapshot's complete periods (now carrying per-period splits) win on every
  date they cover, so each chart's latest point is the stat above it. Only older
  periods and chart-only shapes are queried: 26 trailing 7-day growth periods
  (one HogQL period per read; the qualified-actor CTE chain is shared with the
  snapshot's activity query), cohort/established history periods 6–11, nine
  weekly W0–W8 cohorts, and 30-day MAU at earlier week ends. Growth starts at the
  first period after mobile allowlist events began (week of 2026-05-04).
- MRR history is the FinOps Stripe-book snapshot table (deduplicated by
  `snapshot_date`, known unmapped-price/JPY gaps disclosed); the final point is
  the live book, never a fixture. The MRR/ARPMAU deltas use the same-source FinOps
  change. Cost and Software profit read one ledger (SCA-5490, line membership
  basis `2026-11-28.1`; headline profit basis `2026-12-18.1` from 2026-12-19): `omi_finops.spend_daily` (non-provisional, newest run per
  date and source) and the `omi_finops.margin_daily` view over it
  (`lib/services/finops-ledger.ts`, `lib/wall-ledger.ts`). Cost vs revenue
  stacks each settled ledger day as Real Prod COGS: GCP (usage and the rest
  of prod GCP together), LLM, STT, Fees & Pinecone, Non-GCP infra, and Product SaaS
  & PostHog (`saas_product_runtime`, `saas_posthog`), with unknown lines as
  Other variable/fixed by their flags. The violet line is trial-adjusted
  revenue on the old basis (cash MRR ÷ 30.44 plus `trial_credit_usd_day`; the headline basis also adds
  organic trial credit and recognized prepaid terms, on the tile only). Vendor detail, cash
  revenue and memo lines (Vertex PT, dev GCP, coding plans, engineering
  tooling, one-time GCP from a `gcp_one_time` line, company-overhead and
  one-time SaaS) ride in the tooltip only. Non-GCP infra (API field
  `saasInfra`) holds `infra_non_gcp` only. Product SaaS and PostHog stack even when
  Option A leaves them memo; any other `saas_*` line still flagged all-in
  stacks as Other fixed. A
  `crosscheck` line (the Modulate volume model) is tooltip-only and in no
  total, memo included. One usable-day rule (`ledgerDayGap`) serves the
  chart, the tile, All-in/day, Cost / user and Margin by plan's shared pool: a
  day is usable when margin_daily calls it `current_basis` and `complete`, its
  unrounded line sum reconciles with margin_daily's all-in and variable totals
  within $0.01, and its `variable_margin_pct_7d` is not null. Any other day is
  a gap with its reason: never an older method's number, never $0. The lines
  and the totals come from ONE BigQuery statement (one table snapshot).
  Software profit is Margin 50 (David Zhang 2026-12-19): the trial-adjusted gross margin on profit
  basis 2026-12-18.1 (prepaid terms as revenue, organic trial conversion; David Zhang 2026-12-18),
  target ≥ 50% on the trailing 7 settled days, read as computed by margin_daily's
  `prepaid_basis_*_7d` columns. The view's `profit_headline_basis_version` names 2026-12-18.1 from
  2026-12-19 on a day whose 7-day new-basis figures exist; the tile then shows that basis and its
  provenance line names the other one as `· old basis $X/mo N%` (2026-11-28.1, comparison only). A
  day without the new-basis figures keeps 2026-11-28.1 on the tile and names `· 12-18.1 basis`. Both numbers are from the latest usable day: `Profit / mo` (trial-adjusted revenue minus Real Prod COGS,
  × 30.44) and `Gross margin` (100 × (1 − Real Prod COGS / trial-adjusted
  revenue)). When the view columns are null the admin computes the same
  figures from the lines already read (`in_all_in`, plus Product SaaS and PostHog)
  and `revenue_day_usd + trial_credit_usd_day`. A null 7-day figure shows `—`
  rather than an older day. Legacy mode still draws Cash MRR and Trial-adj.
  The Health stat's ledger label is `Sw profit/mo` (the same 7-day profit);
  legacy rollback keeps `All-in/day`. The hourly margin meter is
  not read in ledger mode and never supplies or extends it. The line under the
  tile reads `7d settled · <date>`, plus `· <date> gap` when a newer day is not
  usable; `No usable ledger day` when none is; `Ledger unavailable` when the
  ledger cannot be read or margin_daily returns no rows (with or without
  spend rows; an empty view is an answer, so it replaces a cached value, while
  a failed query keeps the last good value ≤24 h). The ledger leg is re-read
  every 45 minutes all day (`LEDGER_REFRESH_MS`), since the producer loads
  D−2 around 15:30Z and may publish a corrected run later; a failed re-read
  backs off as every leg does (60 s doubling, ≤30 min). The data-through line
  adds `cost through <newest usable day>`, `cost ledger: no usable day` or
  `cost ledger unavailable`.
  Kill switch: `OMI_TV_COST_SOURCE=legacy` on the admin service restores the
  previous model (`lib/wall-cost.ts`: billing export, vendor APIs, dated
  constants) byte for byte in the API, and the board draws it exactly as
  before: Cost vs revenue keeps the pre-ledger target, fields and overrides
  (target A, over legacy rows) beside the ledger target B (rows with
  `costSource: "ledger"`). The Health, Cost vs revenue and Variable margin
  descriptions are hidden query variables (`${healthHelp}`, `${costHelp}`,
  `${marginHelp}`) that read the health series and pick the ledger text when
  the API serves its ledger-only `costSource` frame, else the pre-ledger
  description byte for byte. `test_fixtures/pre_ledger_panels.json` pins the
  pre-ledger panels; `verify_cost_panel_local.py` runs both targets and the
  help variables in Grafana 13.1.3 + Infinity 4.1.1 (whose JSONata errors on
  an empty result and yields null for a top-level object constructor) and
  records `test_fixtures/cost_panel_grafana_frames.json`: same legacy frame as
  before, pixel-identical legacy render, no error on an empty cost frame, each
  variable's resolved text, and legacy tooltips identical to the pre-ledger
  panels' tooltips. The admin reader
  (omi-admin-billing-ro) needs `roles/bigquery.dataViewer` on the
  `margin_daily` view, as on every table (below). The tile's reducer never
  borrows an older non-null margin. Missing prior MRR/ARPMAU comparisons read
  `history gap`; a zero prior still has no percentage delta.
- Cold-load rules match the wall and converge across Cloud Run instances
  (`lib/wall-series-store.ts`). Each leg's last-good value, retry schedule and
  the day's successful reads live in one doc in the admin Firestore payload cache
  (`admin_stats_payload_cache`, keys `wall-series:v1:leg:<leg>`), so any instance
  serves the shared value at once. One instance fills a leg under a fenced
  lease (`wall-series:v1:lease:<leg>`: holder, token, expiry; 3 min, renewed by
  the holder). A timed-out, failed or contended lease call never counts as
  ownership; the instance serves last-good instead. Every leg-doc write is a
  transaction that checks the lease still carries the writer's token, and merges
  the day's reads by SQL hash (newer wins), so a stale or slow writer can neither
  land nor drop completed reads. A failed renewal or refused write stops the fill
  at its next read; the final write is awaited (inside `after()`) before the
  token-checked release. A fill an instance abandons resumes from its persisted
  reads. Only after the store fails 5 times within 10 minutes does an instance
  fill from process memory, still single-flight. A cold request answers within
  five seconds; failed legs keep their last good value (≤24h, marked stale);
  partial legs retry only their missing reads after two minutes with
  exponential backoff; PostHog reads run one at a time per instance after any
  snapshot refresh. 30-day MAU is read for every day the unit-economics chart
  draws (one read per week of seven daily offsets) and split into `mauPrior`
  (days 7–13, the headline's week-ago priors) and `mauDaily` (the rest) so a
  slow older window never holds back the headline.
  Request-path store calls are bounded at 2 s; a fresh process's first read,
  which also opens the Firestore channel, at 4.5 s, so a new revision serves
  the last good instead of "—".
- Legs are filled off the viewing path. Scheduler `omi-admin-wall-warm`
  (`backend/deploy/scheduler/jobs.yaml`, every 10 min) calls
  `POST /api/internal/wall-warm` (`x-cron-secret`), which refreshes the snapshot
  and runs every leg to completion under the same leases (`warmSeries`). Legs
  are keyed per UTC day, so the day's ~60 PostHog reads start right after
  midnight UTC instead of when the first person opens the board. Before this
  job, on 2026-10-28 the first view at 08:06Z waited about 11 minutes. Once
  every leg is complete for the day, a tick only reads the store. Its response
  lists each leg's day, completeness and controlled reason.
- Cost legs read `omi_finops` tables through `GCP_BILLING_SA_JSON`
  (omi-admin-billing-ro). That identity has **table-level** grants, so a new
  table in a query needs `roles/bigquery.dataViewer` on that table.
  `ADMIN_FINOPS_TABLES` in `lib/wall-finops.ts` lists every table the admin
  reads; `admin-finops-grants.test.ts` keeps the list complete. A denied or
  missing table now names itself in the leg reason (`bigQueryFailure`). Before
  this, five ungranted tables showed up as "table not created" or "key lacks
  scope", and every margin tile was blank.
- Cohort charts roll daily: week-one activation and capture always end 8 days
  back, retained-if-activated 38 days back. The series carry a `maturing` /
  `retainedMaturing` frame (newest closed cohort → now) that the board draws as
  a faint full-height band with a legend entry, so a line never stops
  unexplained.
- Observability: one `wall_series_leg` log line per leg attempt (leg, outcome
  `ok|dark|partial:<class>|timeout|http_<status>|error|lease_lost|store_unavailable`, error class, duration_ms,
  rows, failures, served_stale, instance = revision + process id) and one
  `wall_series_read` line per PostHog read. Aggregates only: no SQL, no ids.
- The headline payload's `status` (and the first row of the "Data & coverage"
  table) gives the oldest leg's data-through day (UTC) across every series and
  how many legs are still filling, so the TV shows stale-but-real data with a
  visible date instead of waiting. A daily BigQuery materialization of per-person
  qualified days remains the long-term replacement for these PostHog reads.

The legacy `/api/omi/stats/wall` payload (Canvas card SVGs, diagnostics) is
unchanged and still served.

MAU keeps two completed 30-day periods to stay within PostHog's query budget;
other usage/cohort trends retain six completed periods. Cohort anchors are still
first-seen proxies, with a bounded 180-day history check, not Firebase signups.
MCP, Windows/web foreground coverage and strict saved-state/source joins remain
incomplete and are disclosed. A bare MCP marker never qualifies.

Local verification (no production Firebase/Stripe key, token minting or Grafana):

```bash
hostctl context
# Follow machine-config's local-container guide; the env command only selects its socket.
~/machine-config/scripts/container-runtime.zsh start
eval "$(~/machine-config/scripts/container-runtime.zsh env)"
source ~/.local/bin/gcp-agent-env.sh ro-prod
python3 web/admin/grafana/verify_wall_local.py serve  # keep foreground in one terminal
python3 web/admin/grafana/verify_wall_local.py provision  # another terminal, same Docker env
python3 web/admin/grafana/verify_wall_local.py reload     # after rebuilding the board JSON
# Python environment with playwright + Chromium installed:
python3 web/admin/grafana/verify_wall_local.py screens [--out DIR]
```

`serve` reads only the authorized PostHog key and Shopify fields from the supplied
local files, uses the existing development admin bypass, binds localhost:3107,
and disables Firebase and real Stripe credentials. Stripe uses the clearly
labeled synthetic fixture at `lib/__fixtures__/wall-stripe.json`. Fixture dates
are fixed; when old, they correctly dim. `--replay /absolute/aggregate.json`
replays a locally saved wall response without changing its source timestamps;
this requires non-production mode and `DEV_BYPASS_AUTH=1`. Production rejects
both fixture modes. Local Grafana binds localhost:3207; the helper intentionally
fails if its container name exists rather than replacing an unrelated instance.
The provisioned board rewrites the proxy URL only in its local copy.

Run records and screenshots are written only to
`/Users/dazheng/workspace/omi/data/run-2026-10-14-omi-tv-metrics/`;
never commit that workspace run directory in the public repository. The local
verifier writes `omi-tv-v3-1920.png` / `omi-tv-v3-1440.png` (default `build-screens/`).
A board still loading when `--wait-seconds` (default 240) runs out is written as
`omi-tv-v3-<width>-partial.png` and reported as a partial board; copy the `-partial` file too.
The funnel board, once checked in, renders as `omi-tv-funnel-<width>.png` (or
`-partial`), and the run ends with a `partial boards:` summary line.
Tracked UI-evidence copies belong under `.agent-artifacts/ui-evidence/`.

Deploy prerequisites and limits:

- Existing admin auth/proxy and Infinity datasource `omi-admin-api` must reach the
  new route. PostHog needs `POSTHOG_PERSONAL_API_KEY`, `POSTHOG_PROJECT_ID` and
  optionally `POSTHOG_HOST`. No production Firebase key is needed by the wall.
- Shopify reuses `SHOPIFY_STORE` and `SHOPIFY_ACCESS_TOKEN`; alternatively supply
  `SHOPIFY_CLIENT_ID`/`SHOPIFY_CLIENT_SECRET` for a client-credentials exchange.
  The app needs **read_orders**. Older history beyond 60 days needs the separate
  approved history scope. Order/line/refund pagination is checked; truncation
  returns null. USD shop-money is required until an approved FX mapping exists.
  `OMI_TV_DEVICE_SKUS` adds approved device SKUs; conservative audited titles are
  a proxy until the SKU/bundle mapping is signed off. Refunds restate sale weeks.
- Stripe uses the existing library's active/past-due status pagination, excludes
  marketplace apps, and includes every price of allowed Omi products. Explicit
  extra enterprise product IDs use `OMI_TV_PLAN_PRODUCT_IDS`; unknown products and
  tiered prices remain coverage gaps. JPY is zero-decimal and never treated as
  USD cents. Non-USD amounts need approved FX; otherwise they are excluded and
  the book is partial. The live book has no fabricated prior/trend. ARPMAU divides available MRR by qualified MAU. Live MRR over completed MAU is
  explicitly dimmed and labeled as a cutoff-mismatched proxy; the contract's
  same-cutoff close still needs a corrected MRR snapshot. Historic corrupt FinOps
  aggregates cannot repair dropped products/JPY from totals alone. Synthetic
  same-cutoff fixtures exercise the strict snapshot arithmetic.
- Billing reuses `infra-costs` billing mode with aggregate-only reads, skipping
  Firestore/ledger diagnostics and the estimated fallback. Select ro-prod ADC
  locally; the runtime billing identity needs its existing BigQuery read/job
  permissions and provider invoice bindings. Missing provider/STT coverage is
  partial and dim; the blended gross margin diagnostic (not Margin 50) is null until recognized
  revenue and complete variable cost coverage are available. Cost/MAU uses the matching 30 days through D−2.
- Payer churn, activated-to-paid, message ratings and trustworthy crash coverage
  need their missing aggregate sources. Zero crash events never produce 100%.

Validation: `npm test`, `npm run typecheck`, `npm run lint` in `web/admin`,
`python3 web/admin/grafana/test_build_wall_dashboard.py`, and `make preflight`.
Opt-in live aggregate smoke checks: `OMI_TV_LIVE_CHECK=1 npm test --
lib/__tests__/wall-live.test.ts` with the authorized read-only source env loaded.


### MCP activity split (2026-10-15 threshold ruling)

WAU, DAU and MAU include UTC days with at least two qualifying MCP successes,
counted from historical raw `MCP Tool Use Succeeded` rows (per-success, unsampled
`schema_version=2`) or the `MCP Daily Activity` snapshot that replaced them
(`wall-mcp.ts`), `initiator=user|unknown`.
`scheduled_agent`, legacy sampled `MCP Tool Call`, and bare `MCP Active` never count.
MCP days deduplicate by the same resolved actor key as app activity. The additive
**MCP-only** split contains people with no qualified app activity in that metric's
window. People who use both retain their primary app platform, so app + MCP-only
splits sum to the headline and nobody is counted twice. ARPMAU and cost/MAU use the
corresponding MCP-inclusive MAU. Cohort, established-retention, saved-creator and
assistant definitions are unchanged/app-scoped; MCP is not silently added there.

Marker availability is observed independently of qualifying days. Before any v2
marker rows are present in the bounded observation history the split is **—**,
with **MCP marker not deployed** in the card and diagnostics. Observed marker rows
with no qualifying people produce **0**, not an unavailable split. A metadata row
carries availability even for an empty qualified result and never enters counts.

A bounded daily cadence screen excludes person/client/UTC-day streams with ≥10
calls, ≥8 positive gaps, ≥2h span, ≥80% one tool, a mean gap of 60–86,400 seconds,
and gap CV ≤0.15. Calls from unflagged clients may still qualify that person.
Regularity statistics remain inside HogQL; no raw identities leave the aggregate.
This is a daily approximation of the threshold evidence. **Cross-day and separated
burst regularity detection is deferred**; client names alone never establish intent.
Activity metrics and derived MAU units carry the MCP schema-2 definition revision.

Private monitor.omi.me cutover, JWT prerequisites and kiosk limits: [platform runbook](../../../backend/charts/monitoring/grafana/README.md).
