# Conversation actions

Only `Actions` is registered in apid. All eight routes require explicit selection and
the account deletion gate. The read-only selection mounts only the live preview.
Analytics and share recipients use Firebase-only authentication per the route manifest.
Keep this unit out of serving allowlists. The separate legacy `Unit` and its 15 policies are exercised by
`TestPolicies` and `TestValidation` (see [design](../../../docs/ports/convwrite/DESIGN.md)).

## Locked conversations

The six by-ID actions use Python's `PaidLockRecovery.eligible` decision.
Only active paid plans can restore access. Trial dates are display metadata.
Unlimited plans skip usage. Plus requires strictly fewer than the catalog's
monthly transcription seconds. Neither own keys nor support credit qualify.
Deferred, exhausted, inactive and free rows stay locked (402). Unreadable
usage returns 503 and increments
`omi_apid_conversation_read_refused_total{route="convwrite",reason="paid_lock_heal"}`.

Selecting this unit requires a valid `SUBSCRIPTION_LAUNCH_DATE`. Route
discovery opens no dependencies and needs no date. Only the Python replay
exercises legacy dispatch behavior for missing or invalid dates. Before
selection, check the date, monthly read percentages and epoch against the
incumbent. A future date means subscriptions have not launched.

The billing month and inclusive launch day use UTC. When enabled by
`FIRESTORE_READ_LEVERS`, the reader checks `usage_month_cache` with the
owner, database, month, cutoff, generation and writer fence. On a miss
it reads `monthly_usage_totals/YYYY-MM` if `usage_month_total` is enabled
and `FSR_USAGE_MONTH_TOTAL_EPOCH` is valid. A ready projection supplies
the full month or the daily counters from the launch day. Unavailable
projections (absent, unready, wrong epoch or invalid shape) use a complete
hourly scan. A failed durable read or invalid final seconds returns 503.
Go leaves cache fills and fenced projection rebuilds to Python.

The existing hourly_usage index covers equality on year and month and
ascending id. After exhaustion, a retained support grant can require
earlier UTC months. Those use full-month totals without a launch cutoff.
A readable credit balance never restores access to a locked conversation.
No new secret, Postgres grant or update path is needed.

## Recorded effects

Reads below count Firestore documents for the single-result fixtures, including
the request gate. The replay checks the Python read ceiling and write count
separately on every request. `TestConversationActionsPython` accepts no
response overrides. A locked Plus title with one hourly row costs 10 / 16
reads below the cap, 7 / 10 at or above it and 7 / 8 for a malformed string.
With a ready projection the recorded title costs 10 / 15 reads below
the cap and 7 / 9 above, including a month with 696 hourly rows. The
cache hit costs 6 / 8, an unready projection with an hourly fallback
8 / 16, and the earlier support-credit month 9 / 16. These routes
have no client paging parameters.

| Action | Go / Python reads | Source and downstream effects |
| --- | --- | --- |
| GET live | 3 / 4 | Refresh capability and beta markers in Redis. Scan two disjoint time bands, up to 200 rows combined (202 / 203 reads at the cap). |
| GET live/preview | Same window scan as live | Check existing admission. Never refresh capability, beta or activity markers. |
| PATCH starred | 6 / 9 | Set starred and return the projected card with the transcribing hold. |
| PATCH visibility | 5 / 6 | Set visibility and owner, clearing the owner for private. Update Redis owner TTL and public set after commit. Private remains available for hidden history. |
| PATCH title | 6 / 10 | Set structured.title and user_title, clear summary_due_at. With Typesense, upsert the indexed fields (9 / 12), delete by owner and id when excluded, or queue a failed write in conversation_search_index_jobs (10 / 12). |
| GET share-recipients | 6 / 7 | Recheck the deletion marker, look up the owner's address, count distinct attendees and return at most five calendar proposals. |
| GET analytics | 5 / 6 | Resolve assigned people before grouping speakers (7 / 7 for one named person). |
| DELETE calendar-event | 5 / 7 | Store null, skip an existing null, invalidate the people stats generation even on retry. |

For either live read, a card with a current draft gist costs one extra masked read per
recording. Both readers drop the gist if speech changed ahead of the next projection.

Every by-id route checks the stored owner path, recording, deletion, pairing,
lock and applicable history rules. Paid lock recovery uses a separate account
and legal-hold fenced update, then invalidates people stats and credits. The
requested edits use the account fence and a source update-time precondition.
The Home commit rotates home_source_version, marks the conversation dirty in
episode_links and resets home_feed_control readiness and generation. Recovery
and calendar unlink can skip a known dirty receipt. Only title calls search.
Folder changes and shared content already belong to other units. Conversation
erasure and standalone task mirroring remain outside this binding.

## Replay

From backend-go, unpack into a disposable directory and check against the real Python handlers.

```sh
cases=$(mktemp -d)
tar -xzf cmd/apidreplay/testdata/convwrite.tar.gz -C "$cases"
(cd ../backend && ../backend-go/scripts/with-firestore.sh env OPENBLAS_NUM_THREADS=1 PYTHONPATH=../backend-go .venv/bin/python -m parity.port_goldens record --unit convwrite --dir "$cases" --jobs 4 --check)
./scripts/with-postgres.sh ./scripts/with-redis.sh ./scripts/with-firestore.sh go test -count=1 -v ./cmd/apidreplay -run TestConversationActionsPython
```

The recorder uses fake Redis and the Firestore emulator. Go uses local Redis
and the emulator. Neither handler uses Postgres. Replay compares status,
recorded headers, typed JSON, document changes, Redis values and TTLs, and
loopback provider calls. Generated revisions and cache generations have UUID
checks. Commit timestamps use the harness time window.

Before selection, verify Firestore read/write access and the existing
conversations index (v3_derived, finished_at ascending, started_at ascending),
Firebase user lookup, flag snapshot access, Redis script and set access,
and the conversation search repair worker. Match ENCRYPTION_SECRET,
REDIS_DB_PASSWORD, FIRESTORE_PROJECT, OMI_FLAGS_FIRESTORE_PROJECT and
the Typesense host, port, protocol, TYPESENSE_API_KEY and
TYPESENSE_CONVERSATION_INDEX_WRITES settings to Python.
