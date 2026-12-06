# Churn factors dashboard

The dashboard manifest, HogQL queries and visual settings define the Churn, conversation readiness, User Behavior and Phone resources sections. The churn charts read the connected Stripe subscription table. The diagnostic charts read mobile PostHog events directly. The readiness charts read saved views generated from the same read-only Firestore snapshot.

## Refresh the readiness views

Run these commands from this directory with Python 3.10+ and Firestore read access. Set `OUT` to a private working directory outside the checkout. Set `COHORT_DIR` to a private directory containing `treatment-ids.txt` and `control-ids.txt`, one Firestore account ID per line, matching the two PostHog rollout cohorts. Set `FIRESTORE_PROJECT` and select the corresponding gcloud configuration or supply `--gcloud-configuration NAME` to all three collectors. The underlying reader also accepts `FIRESTORE_ACCESS_TOKEN`.

```sh
mkdir -p "$OUT"
python3 dashboard_series.py "$OUT/series.json" --cohort-dir "$COHORT_DIR" --project "$FIRESTORE_PROJECT" --previous "$HISTORY/series.json"
python3 dashboard_checkpoints.py "$OUT/series.json" "$OUT/checkpoints.json" --project "$FIRESTORE_PROJECT"
python3 dashboard_latency.py "$OUT/series.json" "$OUT/latency.json" --project "$FIRESTORE_PROJECT"
python3 history.py "$HISTORY" "$OUT/series.json" "$OUT/latency.json"
python3 build.py views "$HISTORY/series.json" "$OUT/checkpoints.json" "$HISTORY/latency.json" > "$OUT/views.jsonl"
```

To reproduce a particular read, add `--snapshot YYYY-MM-DDTHH:MM:00Z` to the first command within Firestore's supported read-time window. Every collector uses that read time. The cutoff is the last whole hour at least 20 minutes before the snapshot. Daily bins use New York time. The trailing-week distribution pools observations across the window.

`HISTORY` is a second private directory that keeps the days of earlier runs. `history.py` replaces the days the new run read and keeps every earlier day as published, so the daily charts grow by the days between refreshes. Omit `--previous` on the first run. A run reads seven local days before the cutoff's day by default; `--days N` reads more. With `--previous`, the window also starts no later than the stored cutoff's day and reaches back to the first day of that day's calendar week and month, because pooled percentiles and the per-period account threshold cannot be added up from days. A refresh late in a month therefore reads the month from its first day; earlier months are never read again. `history.py` refuses a run that would leave a missing day or a week or month read only in part. `--cutoff YYYY-MM-DDTHH:00:00Z` ends the window at an earlier whole hour to rebuild a closed range.

### Which database to read

Every collector takes `--database`, by default `(default)`. Production moved to the database `omi-uc1` on December 5, 2026 at 23:37 UTC. Checked the next day, `(default)` still received every new conversation row a fraction of a second after `omi-uc1`, so both gave the same picture. The two differ for rows from before the move: in `omi-uc1` a copied document's creation time is the time of the copy, not of the original write. Record creation, **Card and transcript** and the After End **Conversation ready** line all read that creation time. Read `(default)` while it still receives new rows. After switching to `--database omi-uc1`, do not re-read days before December 6, 2026: keep them from the stored history, and start the window with `--days` no earlier than that date. The rule that a refresh re-reads its open calendar month would otherwise replace the first days of December with copy times.

### Publish and check

Each line emitted by `build.py` contains a PostHog connector tool name and its input. For a refresh, look up the views by name and use `view-update` with the existing ID, current `edited_history_id` and rendered query. Create only missing views. Update the cutoff in the selector text after the views are current. The collector writes anonymous aggregates. Keep these files and cohort memberships outside Git.

A chart can only show the dates its view holds, so a chart that stops short is a view that was not refreshed, not a chart setting. The view queries are tens of kilobytes of literal rows. After each `view-update`, compare the stored view with the rendered SQL before trusting the charts: `count()`, the sum of every numeric column and `sum(lengthUTF8(...))` of every text column must match the local rows. Then recalculate the dashboard tiles, because a tile keeps its cached result for hours. Insight descriptions are limited to 400 characters. A run without `--card-pass-log` still renders `automatic_card_builder_week`, with every card in the missing-decision row; leave that view as it is unless the log export was supplied.

A whole run from November 18 took about an hour and a half, most of it the latency collector. A collector that meets an expired Google token asks `gcloud` for a new one once and carries on.

## Rebuild the panel

1. Run `python3 build.py setup`. Use the generated dashboard and SQL variable definitions to create missing entities. Reuse the project variables **Conversation readiness** and **Timeline** when present. Note their UUIDs and the dashboard ID.
2. Install the views above. The live churn queries require `stripe.stripe.subscription`, the two rollout cohorts, and the subscription metadata UID mapping to PostHog distinct IDs. PostHog supplies release annotations from the target project.
3. Render the text tiles and saved insights using the cutoff saved in `series.json`.

   ```sh
   python3 build.py tiles --project "$POSTHOG_PROJECT" --dashboard "$DASHBOARD_ID" \
     --variable "$VARIABLE_UUID" --timeline-variable "$TIMELINE_UUID" \
     --treatment "$TREATMENT_COHORT_ID" --control "$CONTROL_COHORT_ID" \
     --series "$OUT/series.json" > "$OUT/tiles.jsonl"
   ```

   Set `--host` for a different PostHog region. Apply the emitted calls when building a new dashboard. For an existing dashboard, match insight titles and text headings first. Update matching definitions in place to preserve their links. When upgrading a dashboard with a single **Conversation readiness within 5 minutes** tile, rename it to **Fresh audio · Conversation readiness within 5 minutes**, apply the generated query and visual settings to that insight and create the Old audio insight if missing. Apply the new layout to place them side by side.
4. Fetch the dashboard with `dashboard-get`. Save the dashboard object containing its ID, complete tile list and customization to `$OUT/dashboard.json`. Run `python3 build.py layout "$OUT/dashboard.json"` and apply the emitted `dashboard-update` after all insights have tiles. Grouped text tiles also receive group membership in this step. Run each section's insights to verify data access.

## Timeline

The four **New accounts: first week** charts use a fixed daily interval. Their queries read PostHog events directly and return each New York sign-up date from today minus 30 days through today. They update as events arrive. The first-week activity window uses UTC calendar days, so recent cohorts are provisional. Capture dates before December 5, 2026 are blank because tracking was incomplete.

With **Timeline → Chart default**, select **grouped by → day, week, or month**, then **Preview**. Each insight stores its own default interval and uses its original lookback when that interval is selected. Choose **Daily · 30 days**, **Weekly · 12 weeks**, or **Monthly · 6 months** to set the time scale across the dashboard. An explicit Timeline preset takes precedence over **grouped by**. A bounded dashboard date override selects a custom range. The three recording-mode comparisons follow the time window. Cards labeled Today or Trailing 7 days retain their named windows.

Firestore charts cover the dates of the stored history. The calendar view pools raw observations into New York calendar weeks starting Monday and calendar months. The first and last buckets can be partial. A single run covers eight local dates by default and includes 48 hourly buckets. Stripe and phone queries use their existing PostHog project time zone. Readiness percentages use conversation counts for the period. The legacy account median applies the five-record threshold within each period. Refresh all collectors when upgrading older snapshot files to generate the calendar distributions.

## Restore the Phone resources layout

Run `python3 build.py layout "$OUT/dashboard.json" --group phone-resources` to render a patch for just this section of an existing board. Apply the emitted `dashboard-update`. The input needs all eight phone insights, the section note with its text body, and the dashboard's existing group settings. When the connector shortens a large dashboard response, use the full dashboard JSON from the PostHog API.

`phone-resources.json` defines the section relative to its top row. The builder places it after the preceding sections. The four battery charts by app state each span six of the twelve desktop columns. The top row contains the mean and median. The next contains P90 and P99. The Timeline variable controls the time buckets on all four.

## Change the audio group on one tile

On **Time in each batch stage · median**, open **⋯ → Set override → Properties**. Choose the event property `age_bucket` and the **equals** operator. Enter `Fresh audio` or `Old audio` exactly, confirm the value with **Add**, then select **Submit**. To return to All audio, remove this property and submit. PostHog saves this override for viewers of this tile. The dashboard toolbar controls the whole dashboard.

For this SQL insight, `age_bucket` binds to the conversation audio class from Firestore. Type the label in the value field because PostHog suggests values seen on events. The chart defaults to All audio and pools the underlying intervals when both classes are selected. An unrecognized value alone returns no rows. Each daily point is the median of observed, chronologically ordered timestamp pairs for that stage. The All median uses all qualifying pairs before splitting. Preserve the tile override when updating the saved insight.

## Reading the charts

- The Fresh audio and Old audio comparisons count eligible conversations once each. Fresh means every required piece arrived less than 600 seconds after capture ended. Old means at least one required piece arrived 600 seconds or more after capture ended. Late duplicate uploads do not change the class after speech coverage is complete. Conversations without matched batch audio only contribute to All audio. Each comparison uses its own eligible conversation count for all three lines, including Record created.

- All three readiness clocks start at the last recorded speech. Record creation uses Firestore document creation time. Its historical five-minute rate takes the median account rate among accounts with at least five qualifying records. Its duration lines pool individual records from those accounts. A record already created when speech ends contributes zero seconds.
- Transcript readiness requires persisted speech coverage for an automatically ended v3 conversation eventually visible on Home. Unmatched conversations use their speech-landed timestamp. Combined readiness takes the later of transcript readiness and document creation. The selector applies to seven speed charts. The two audio comparisons, stage funnel and percentile lines have fixed definitions.
- The time budget stacks only ordered, fully traced conversations, capped at five minutes. The percentile charts use uncapped elapsed times and valid adjacent intervals, with separate sample sizes for conversations and deduplicated audio units. Missing completion timestamps reduce coverage. Recent observations have less follow-up.
- Diagnostic opens count every mobile `Diagnostics Opened` event. The churn-analysis ratio divides distinct openers by distinct `Conversation List Item Clicked` users in the same calendar period, counting each group independently. The OS filter includes iOS, iPadOS and Android. Weeks start on Monday. The selected date range can cut off the first or last period.

The **Home live transcript · verified passage on open** table uses the existing mobile `Product Value` event. Probed counts sampled first detail results from the Home live slot. Verified requires foreground detail to display a hittable text paragraph ending at the tapped last-speech timestamp (50 ms rounding tolerance). Ready uses the first local observation of the same segment on that Home card, if available, or the verified detail frame. Render uses the verified frame. Both are elapsed from the last speech and include time waiting for the user to open Home. The finished-card clock still uses the Firestore creation timestamp. The two populations differ. Unopened cards, failed opens that never show a result, and old builds have no observation. An unverified first result contributes to Probed only. Later scrolling does not generate another event.

The two integer properties ride on the existing event under its existing sampling rule. The chart uses a bounded date filter on PostHog events. It adds no capture call, Firestore operation, scheduled refresh, or warehouse import.

### After End

The **After End** charts time conversations a person closed with End, from stamps the server already keeps on the conversation row. Three charts named **time to each stage** (median, P90, P99) draw one line per result, in the form of the batch checkpoint charts. Four more show one result each with the same five lines as the readiness time charts. The batch checkpoints for these conversations have their own charts, described under **Manually ended conversations** below. Refresh their view with the same snapshot minute as the readiness run and save the SQL as the view `conversation_user_end_latency`.

```sh
python3 dashboard_end.py "$OUT/end.json" --sql "$OUT/user_end_view.sql" --project "$FIRESTORE_PROJECT" \
  --snapshot "$SNAPSHOT" --previous "$HISTORY/end.json"
cp "$OUT/end.json" "$HISTORY/end.json"
```

- The clock starts when the End request reached the server (`v3_end_requested_at`). The summary pass writes that stamp, so an End without it is counted in `ended` only: the row predates the stamp, its request was not matched, or its summary pass has not settled. The slowest Ends of the latest day therefore appear at a later refresh, and its mean and P99 read low until then.
- **Conversation ready** is the later of document creation and the row's speech-landed stamp. **Title** is the first valid title, **Summary** the summary completion stamp and **Post-processing** the conversation-created delivery to apps and integrations, the last step the row records. Memory extraction stores no completion time. A result already stored at the request counts as zero seconds; the charts draw it at 0.001 minutes because their scale is logarithmic.
- Ends are placed in New York days by request time. Desktop captures, hidden, discarded and deleted rows are left out. A run reads seven days and re-reads them at the next refresh; `--previous` keeps the stored days before that window (omit it on the first run). The private output holds each day's elapsed seconds, so weeks from Monday and months are pooled again from individual Ends at every run. A few Ends whose audio reached the server hours later dominate the mean and P99.

### Manually ended conversations

The readiness collectors time only conversations that ended by themselves. Three charts named **Manually ended · time to each batch checkpoint** (median, P90, P99) apply the same checkpoint calculation to the conversations a person closed with End, with the same five lines and colours as the batch checkpoint charts beside them. Save the SQL as the view `conversation_user_end_checkpoint_times`.

```sh
python3 dashboard_end_checkpoints.py "$OUT/end_checkpoints.json" --sql "$OUT/user_end_checkpoints_view.sql" \
  --project "$FIRESTORE_PROJECT" --snapshot "$SNAPSHOT" --previous "$HISTORY/end_checkpoints.json"
cp "$OUT/end_checkpoints.json" "$HISTORY/end_checkpoints.json"
```

- Every v3 conversation row says whether a person ended it (`manual_end`), so these charts reach back as far as the readiness history. The time of the End request is stored only since December 3, 2026, so the clock here is the last recorded speech (`finished_at`), as on every readiness chart, not the request. The run prints the median distance between the two for the rows that carry both.
- A checkpoint is passed when enough of the conversation's speech has passed it, by the same coverage rule as the readiness collectors. **Record and transcript** is the later of the written transcript and the creation of the conversation document. Each line counts the conversations that have matched batch audio and a timestamp for that checkpoint; `ended` in the view is every user-ended conversation of the period, timed or not. There is no upper time limit.
- The scope is the After End scope (Home-listed rows with `manual_end`, without desktop captures, discarded and deleted rows), less media imports, which the readiness collectors also leave out. Conversations are placed in New York days by last speech. `--days` and `--previous` behave as for the After End run, and the private output keeps each day's seconds so weeks and months are pooled again from individual conversations.
- The After End charts and these charts answer different questions: After End starts at the tap and follows the title and summary; these start at the last speech and follow the audio through the batch pipeline.

### Automatic card creation and builder decisions

The additional weekly table pools all eventually Home-listed automatically ended v3 conversations in the same snapshot. Its creation P90 uses the physical document creation time for each card. A document created before the last speech contributes zero. Sufficient saved words use the existing capture-coverage calculation, including streaming fallback and the existing unmatched-recording time-overlap heuristic. Text and card creation can occur in either order. Additional wait measures the positive difference between their elapsed times. The legacy series has a different eligibility rule.

After deploying the builder change, export Cloud Logging records for the observation period through the snapshot to a private file. Include earlier deliveries for cards that predate the range. Supply that file as `--card-pass-log` to `dashboard_latency.py`. For example, use the following filter with the project's serving builder service and explicit UTC bounds. Check export limits before interpreting coverage.

```sh
gcloud logging read 'resource.type="cloud_run_revision" AND resource.labels.service_name="backend-sync" AND textPayload:"event=v3_card_pass" AND timestamp >= "START_UTC" AND timestamp <= "SNAPSHOT_UTC"' \
  --project "$FIRESTORE_PROJECT" --format='value(textPayload)' > "$OUT/card-pass.log"
```

The accepted named task carries its enqueue-call and scheduled times. A duplicate leaves the original payload intact. Immediate tasks can have a rounded schedule slightly before the call and count as zero scheduled wait. The due-to-writing-pass interval includes earlier deliveries and earlier passes within the same delivery. Source changes, busy owners and refused wakes without a proven card remain unattributed. A retried owner delivery alone cannot establish a card retry.

The confirmed transaction batch supplies the target ID. The collector verifies its window, recording set and creation-time bracket. Earlier deferrals and transaction replays require the same owner and exact source claim intervals as the matched write. A card can own several sources and a source can feed several cards. A subset of a larger card's claims leaves an earlier decision unattributed. Fragmented sets over 64 claims keep the physical creation evidence and omit the earlier-claim join.

A finished publication at birth uses Firestore createTime. A later observed transition on a previously created ID uses the time the committed batch returned, an upper bound. The first observed publication can miss an earlier transition. The table shows independent sample counts and overlapping decisions. With an empty log export all eligible cards remain in the missing-decision row. Sampling selects 4 of 256 owner hash buckets and emits at most 12 card lines per committed or retried batch. The existing queue, metrics and Firestore operations serve the trace. The dashboard refresh adds one aggregate saved view, `automatic_card_builder_week`.
