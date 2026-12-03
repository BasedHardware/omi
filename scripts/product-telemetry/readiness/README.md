# Churn factors dashboard

The dashboard manifest, HogQL queries and visual settings define the Churn, conversation readiness and User Behavior sections. The churn charts read the connected Stripe subscription table. The diagnostic charts read mobile PostHog events directly. The readiness charts read seven saved views generated from the same read-only Firestore snapshot.

## Refresh the readiness views

Run these commands from this directory with Python 3.10+ and Firestore read access. Set `OUT` to a private working directory outside the checkout. Set `COHORT_DIR` to a private directory containing `treatment-ids.txt` and `control-ids.txt`, one Firestore account ID per line, matching the two PostHog rollout cohorts. Set `FIRESTORE_PROJECT` and select the corresponding gcloud configuration or supply `--gcloud-configuration NAME` to all three collectors. The underlying reader also accepts `FIRESTORE_ACCESS_TOKEN`. To populate build attribution as part of the same refresh, set `POSTHOG_PROJECT` and `POSTHOG_PERSONAL_API_KEY` (query read access).

```sh
mkdir -p "$OUT"
python3 dashboard_series.py "$OUT/series.json" --cohort-dir "$COHORT_DIR" --project "$FIRESTORE_PROJECT" --posthog-project "$POSTHOG_PROJECT"
python3 dashboard_checkpoints.py "$OUT/series.json" "$OUT/checkpoints.json" --project "$FIRESTORE_PROJECT"
python3 dashboard_latency.py "$OUT/series.json" "$OUT/latency.json" --project "$FIRESTORE_PROJECT"
python3 build.py views "$OUT/series.json" "$OUT/checkpoints.json" "$OUT/latency.json" > "$OUT/views.jsonl"
```

To reproduce a particular read, add `--snapshot YYYY-MM-DDTHH:MM:00Z` to the first command within Firestore's supported read-time window. Every collector uses that read time. The cutoff is the last whole hour at least 20 minutes before the snapshot. Daily bins use New York time. The trailing-week distribution pools observations across the window.

Each line emitted by `build.py` contains a PostHog connector tool name and its input. For a refresh, look up the seven views by name and use `view-update` with the existing ID, current `edited_history_id` and rendered query. Create only missing views. Update the cutoff in the selector text after all seven views are current. The collector writes anonymous aggregates. Keep these files and cohort memberships outside Git.

## Rebuild the panel

1. Run `python3 build.py setup`. Use the generated dashboard and SQL variable definitions to create missing entities. Reuse the project variable named **Conversation readiness** if it exists. Note its UUID and the dashboard ID.
2. Install the views above. The live churn queries require `stripe.stripe.subscription`, the two rollout cohorts, and the subscription metadata UID mapping to PostHog distinct IDs. PostHog supplies release annotations from the target project.
3. Render the text tiles and saved insights using the cutoff saved in `series.json`.

   ```sh
   python3 build.py tiles --project "$POSTHOG_PROJECT" --dashboard "$DASHBOARD_ID" \
     --variable "$VARIABLE_UUID" --treatment "$TREATMENT_COHORT_ID" --control "$CONTROL_COHORT_ID" \
     --series "$OUT/series.json" > "$OUT/tiles.jsonl"
   ```

   Set `--host` for a different PostHog region. Apply the emitted calls when building a new dashboard. For an existing dashboard, match insight titles and text headings first. Update matching definitions in place to preserve their links.
4. Fetch the dashboard with `dashboard-get`. Save the dashboard object containing its ID and tiles to `$OUT/dashboard.json`. Run `python3 build.py layout "$OUT/dashboard.json"` and apply the emitted `dashboard-update` after all insights have tiles. Text tiles receive their layout at creation. Run each section's insights to verify data access.

## Reading the charts

- All three readiness clocks start at the last recorded speech. Record creation uses Firestore document creation time. Its historical five-minute rate takes the median account rate among accounts with at least five qualifying records. Its duration lines pool individual records from those accounts. A record already created when speech ends contributes zero seconds.
- Transcript readiness requires persisted speech coverage for an automatically ended v3 conversation eventually visible on Home. Unmatched conversations use their speech-landed timestamp. Combined readiness takes the later of transcript readiness and document creation. The selector applies to seven speed charts. The three-way comparison, stage funnel and percentile lines have fixed definitions.
- The time budget stacks only ordered, fully traced conversations, capped at five minutes. The percentile charts use uncapped elapsed times and valid adjacent intervals, with separate sample sizes for conversations and deduplicated audio units. Missing completion timestamps reduce coverage. Recent observations have less follow-up.
- Diagnostic opens count every mobile `Diagnostics Opened` event. The churn-analysis ratio divides distinct openers by distinct `Conversation List Item Clicked` users in the same calendar period, counting each group independently. The OS filter includes iOS, iPadOS and Android. Weeks start on Monday. The selected date range can cut off the first or last period.

## Mobile release attribution

The Mobile releases tables distinguish three clocks. The app supplies platform and package build on identified production events. Account-level server outcomes use evidence available before their measurement window. The two rollout cohort IDs and matching private membership files describe assignment. Compare builds within a fixed assignment and cut the analysis at the actual rollout date. Effective flag use requires a client/worker exposure or an observed code-path result.

* **Adoption and behavior.** Active people, diagnostic visits, unique readers and received recording starts are grouped by event build. The same-account table pairs consecutive complete New York days with one observed release per platform per day. It exposes both build numbers, paired account count and before/after activity. An account may switch devices or downgrade. Silent installs have no observed adoption time. Event sampling and analytics consent affect coverage.
* **Processing.** The standard refresh reads account/hour observations into memory and publishes aggregate counts. For an offline refresh, export the observations to a private directory. Use complete UTC hours covering the collector window plus the maximum conversation duration and one preceding hour. Render each slice with the command below, run the SQL in PostHog, and download the result as CSV with its header. Use disjoint date slices if the export limit is reached. The importer rejects incomplete result counts and duplicate account-hours.

  ```sh
  python3 build.py release-hours --since "$START_EPOCH" --until "$END_EPOCH" > "$OUT/build-hours.hogql"
  python3 dashboard_series.py "$OUT/series.json" --cohort-dir "$COHORT_DIR" --project "$FIRESTORE_PROJECT" \
    --build-hours "$OUT"/build-hours-*.csv
  ```

  Continue with checkpoints, latency, views and tiles as above. Only aggregate counts enter the seventh view, `conversation_readiness_mobile_release`. This table uses the account's release in the **complete UTC hour preceding capture start**, then measures card and transcript readiness from last speech with the same classifier as the funnel. The proxy works across delayed uploads. Multiple releases in the evidence hour are mixed. Missing evidence stays unknown, including when no CSV is supplied. A device-specific build at capture can differ from that account-level observation. Legacy snapshots yield an empty release view.
* **Paid churn.** Each subscription paying at New York midnight stays in its denominator through that day. The cohort uses the previous calendar day's build evidence mapped via Stripe metadata UID. Unknown includes inactive payers and unmapped subscriptions. Multiple observed platform/builds form a mixed group. The analysis unit matches the dashboard's Stripe subscriptions. Compare rates together with the paying and ended counts.
* **Battery and other resources.** Discharge is the sum of percentage-point losses per eligible observed hour, with same-build, unplugged endpoints, no observed charging and a one-hour gap limit. This is whole-phone discharge. Show measured people and hours next to the rate. The fleet resource pilot exposes CPU, sampled RSS, attempted upload bytes and WAL write volume by platform/channel and allowlisted build band. Pin both builds before comparing them. Fleet histograms have no account key. Private support exports and local per-save journal logs have a separate purpose. A fleet percentile can be compared across builds but cannot supply an individual payer's resource measurement.

The separate **Mobile Recording Resource Sample** pilot supplies the identified resource table. It requires a supporting app build and both pilot flags. Each row is an in-process recording/upload interval, at least one minute, sampled at most once per process hour between identity/consent resets. The journal setting reads the same client switch as the journal feature at the two endpoints. Unsupported and mixed settings stay separate. PostHog’s default ingestion sampler applies. The table reports measured people, intervals and hours. Repeat with both arms admitted to the measurement pilot.
