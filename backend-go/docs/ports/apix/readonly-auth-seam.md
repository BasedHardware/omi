# Read-only user admission

Python evidence is pinned to `origin/main` at `3c826f03a0f6487e1509221f3f0c90f52f110905`.
Paths below are relative to `backend/`. E denotes `utils/other/endpoints.py`.

## Mount contract

Declare **both** what the handler does and what admission may do. A GET can write in either place.

| Policy | Permitted behavior |
| --- | --- |
| `EffectPureRead` | Handler and its callees only read. |
| `EffectReadWithCache` | Handler may maintain a derived cache. Read-only mounting requires method and pattern approval. |
| `EffectMutation` | Handler can change authoritative state, including activity it records itself. Full mount only, as for legacy unclassified handlers. |
| `AuthReadOnly` (zero) | No activity calls or writes, even with a hook installed. For an ordinary owner GET use Firebase user / admin UID verification and `GateEnforced`. |
| `AuthWithActivityHooks` | Full mount only. Requires `Config.ActivityHook`, `GateEnforced` and exclusively Firebase user / admin UID authentication. |

`Policy.AuthActivity` selects the mode per route. Unknown modes fail at mount.
`MountReadOnly` rejects a whole unit if any route requests hooks, even with cache approval.
It never downgrades parity silently. Existing public and deletion-recovery policies retain
their gates. An ordinary owner read should declare the following alongside its existing policy.

```go
p.Effect = apix.EffectPureRead
p.AuthActivity = apix.AuthReadOnly
p.Deletion = apix.GateEnforced
```

The server authenticates, checks deletion and configured fences (including BYOK), and
applies the shell limiter. Only then can the hook run once, synchronously before dispatch,
with the request deadline, verified tenant, method, mounted pattern and three untrusted
client hints. It gets no token, keys, body, mutable principal or response channel. A hook
must handle best-effort failures internally, respect cancellation, fence writes at storage
and avoid logging identifiers. The shell checks interruption before and after the hook.
Python records telemetry **before** BYOK. Go deliberately skips all activity on refused
admission. The port supports Python activity on accepted requests. No adapter is installed here.

For zero-write shadow traffic, also use read-only authenticator, gate and fence adapters
and no mutating rate counter. The activity mode cannot police arbitrary injected I/O.
Keep security fences in both modes. Route activity to a separate writer or write endpoints
before cutover, and check whether an immediate unlock changes the GET result. Keep
routes needing inline recovery on full mounts. This change leaves route declarations,
selection and production wiring alone (`backend-go/cmd/apid/selection.go:61–62,109–120`).

## Python request order and cost model

E:312–364,372–409 runs inline on ordinary GETs. Only a budgeted request waits on
a worker and may abandon it with a retryable 503 (E:271–295,326–336,
`utils/other/request_deadline.py:140–174`). There is no fire-and-forget registration
or unlock job. Optional work adds latency and can change data read by the handler.
E:366–370 skips activity and cohort preload on `/v1/telemetry/fleet` and
`/v1/users/client-state`, retaining BYOK. The separate Python readonly dependency
(E:298–309) retains cutover, routing and BYOK too.

Counts below are per reached branch and successful attempt. R/W count Firestore
document reads/writes. A query returning n documents costs Q(n) = max(1,n) reads
including the empty-query minimum. Count one Redis command per script invocation,
with internal mutations shown separately. Add retries, script loads, partial attempts
and optional branches actually taken. These are operation counts, excluding index
billing, provider internals, logs and metrics. A single fixed request total would be misleading.

### Registration

There is no separate `update_user_last_active` call. E:372–398 calls these two
helpers independently and swallows errors. Each valid input issues **one Redis SET NX EX
600**, even on contention. Losing costs 0R/0W. Winning or Redis failure permits the
Firestore path. Invalid inputs cost zero for that helper. Locks expire without release
(`database/redis_db.py:1376–1399`).

| Helper and key under `users:{uid}:` | Firestore on admission |
| --- | --- |
| `record_user_platform`, `platform_write:{coarse}` (`database/users.py:150–178,222–281`) | Desktop/mobile/web alias → 1R on `users/{uid}`, 1W for last_active_platform/os/at, per-class timestamp and platforms_used union. Also fills missing signup_platform/os/at. Masked update for existing users when enabled, merge otherwise or after NotFound. Merge adds the privacy write below. |
| `record_client_device`, `client_device_write:{id}` (`utils/client_device.py:65–89`, `database/users.py:181–219`) | Android, iOS, Linux, macOS, web or Windows plus eight hex digits → lowercased `platform_hash`. 1R + 1 merge W on `users/{uid}/client_devices/{id}` for platform, class, last_seen_at, optional app_version and first_seen_at on create. No label supplied. |

Both winning costs 2R + 2W masked or 2R + 3W with a root merge, before other admission
steps. The SDK commit wrappers (`database/_client.py:143–166`) add one
`batch_pipeline_privacy/{sha256(uid)}` token per root upsert without an existence
precondition. A masked existing-document telemetry update, device write or locked-bit
update adds none. These fields produce no late erasure intent
(`database/batch_privacy_write_fence.py:102–154,263–293,359–375`,
`database/batch_privacy_attempt.py:16–18`, `database/batch_privacy_late_intents.py:36–80`).
With Redis configured and outside backoff, token invalidation tries up to three
WATCH + GET cycles, stopping on a newer revision or doing MULTI/SET EX 330/EXEC
(`database/batch_privacy_write_cache.py:20,224–253`).

### Locked-content recovery

E:264–268,400–405 invokes `utils/locked_content_recovery.py` (L) after BYOK
for GET, POST, PATCH and PUT with a request. Off by default, zero I/O until
`LOCKED_CONTENT_RESET_RECOVERY_ENABLED=true` (`utils/locked_content_flags.py:6–7`).
L:51–146 defers operational exceptions without refusing auth. Earlier commits survive.
No transcription, AI or new processing intent is scheduled.

1. L:63–88 checks `users:{uid}:locked_content_reset:done:{YYYY-MM}` with GET.
   Hit costs one Redis read. Otherwise SET NX retry for 60s, then SET NX lease for
   300s only if retry won. Stop on either loss. A lease winner spends 1R on
   `users/{uid}/locked_content_recovery/reset` and always attempts one token-checked
   release script (GET, DEL if owned, `database/redis_db.py:1624–1630`). Already
   complete adds one done SET expiring at next UTC month, minimum 1s.
2. L:90–112 checks ordinary managed plan eligibility before memories, again before
   actions and again before conversations. Only `plan_within_allowance` and
   `plan_unlimited` pass. Charge each attempted check as below.
3. Each reached query selects IDs with limit 100. For row counts m, k, a, c the
   four queries cost Q(m)+Q(k)+Q(a)+Q(c) R. Each nonempty page commits once
   (`database/locked_content.py:12–52`). Under `users/{uid}` the writes are

| Collection | W and additional effects |
| --- | --- |
| `memories`, `memory_items` | m+k unlocks (`is_locked`, `promotion.is_locked`) plus 1W per nonempty page to `memory_state/released_memory_changes_v1` (`database/memories.py:1842–1875`, `database/memory_change_head.py:29–79`, `database/memory_collections.py:9`). |
| `action_items` | a unlocks including updated_at. Two Redis scripts even for an empty query, marking the external version busy, tracking a writer and publishing a 7-day version when clear. Uncertainty can leave a persistent poison marker. If a > 0 add INCR + EXPIRE 7 days on `ail:ver:{uid}` (`database/action_items.py:1173–1193`, `action_item_fence.py:19–41`, `action_item_versions.py:21–56,81–96`, `action_items_cache.py:65–67,102–122` in the same directory). |
| `conversations` | c unlocks with Home source-version changes, c dirty `episode_links/{id}` receipts and 1W to `episode_links/home_feed_control` if c > 0. One Redis SET for people stats generation (86400s) even when empty if connected (`database/conversations.py:6047–6064`, `database/home_feed_writer.py:50,175–215,223–317`, `database/people_stats_cache.py:36,75–76,201–209`). |

Actions and conversations each enter an external fence. Live success costs 2R
(`account_deletions`, `legal_hold_deletion_gates`), no W. Local TTL reuse can
cost zero. Certified mode adds 1R for privacy version, then session reuse or
the 30s cache below, falling back to live reads on misses. Shadow keeps the
live decision and also evaluates candidates (`database/legal_holds.py:1221–1316`,
`database/privacy_negative_cache.py:22–31,69–124,146–235,250–278`).

L:113–146 attempts SET `credits_invalidated:{uid}` EX 120 and DEL
`fair_use:stage:{uid}` once unlocking starts, even on partial failure
(`database/redis_db.py:1650–1659`, `utils/fair_use.py:452–457`).
Only four short pages add 1W for completed_period/completed_at and one done SET.
A full page leaves work for another request. Four full pages therefore cost
**503 W** (400 unlocks, 2 memory heads, 101 Home writes), excluding eligibility.
Four empty pages with ordinary live fences cost 9R and 1W including the checkpoint,
plus eligibility. With Redis available the empty success path uses 10 logical
commands (done GET, retry, lease, two action scripts, people SET, credits SET,
fair-use DEL, done SET, release), before optional caches.

### Eligibility can write even when no content unlocks

- `utils/subscription.py:1590–1686` bypasses BYOK here. Reviewer and probe
  short circuits cannot unlock. Ladder returns None (`utils/ladder_v1.py:50–53`).
  Each subscription lookup uses request memo / 60s cache or 1R on the user.
  Promotions can add a grant projection (1R unless shared). Expired paid plans
  project basic in memory (`database/users.py:2592–2673,2837–2891`).
- Missing subscription creates basic with 1 root merge W plus the privacy token.
  Legacy free migrates with 1 update W. Add 1R for first-week transaction or
  2R for campaign transaction (user and `referral_accounts`). The basic migration
  preserves its grant. Each subscription writer scope runs two Redis generation
  scripts, including the nested campaign scope (`database/users.py:2200–2207,2250–2309`,
  `database/referral_campaign.py:51–52,371–430`, `utils/referral_campaign.py:175–183`,
  `database/fsr_read_cache.py:378–418`).
- Unlimited skips usage. Finite plans with an active launch use the 60s month
  cache, then either Q(h) hourly reads or 1R for `monthly_usage_totals/YYYY-MM`.
  A stale projection can rebuild transactionally with 2 fence R, user and total
  rereads, Q(h) month reads and 1 total W. Stop early on a missing root or
  concurrent repair. Fallback may additionally scan `hourly_usage` since launch.
  Count actual rows, typically up to 744 per month. Optional shadow comparison
  reads up to 745 rows (`utils/subscription.py:1497–1532`,
  `database/user_usage.py:603–699`, `database/monthly_usage_totals.py:59–60,157–275`,
  `database/monthly_usage_observation.py:16–31`). Spent plans may read support
  credit (1 user R) and apply the same monthly cost to prior months. Credit
  cannot authorize recovery (`utils/support_credit.py:187–203,219–265`).

### Other admission effects and HTTP outcomes

The following costs are independent of the activity switch.

- E:157–213,346–361 verifies the token and key family (401 on rejected credentials,
  `utils/api_key_families.py:51–56`). No application Firestore or Redis writes.
  Read scope and owner binding are local (`database/fsr_read_cache.py:46–61,104–142`,
  `database/firestore_tier_context.py:47–69`).
- E:98–134,361 checks `account_deletions/{uid}` using the 30s marker cache or 1R.
  No marker W. Absence is cacheable, found statuses require the found-cache flag.
  Blocked gives 403, unavailable gives 503 (`database/account_deletion_marker.py:29–71,96–112`,
  `database/account_deletion_policy.py:87–89`).
- E:246–261,362 may enforce cutover outside control paths. One Redis EVAL checks
  writers and can initialize a persistent epoch with SET NX. With open build floors
  and epoch, one idle GET can avoid the 1R on `users/{uid}/account_cutover/state`.
  Safe idle publication adds one conditional EVAL (SET EX 60). Denial can be
  403, 426 or 503 (`utils/account_cutover/access.py:108–170,232–263`,
  `database/account_cutover.py:15–74,100–102,179–194`).
- E:57–68,363 resolves active directory routing outside control paths. One Redis
  epoch GET even on a 300s process hit, SET NX without expiry if absent and
  another GET on a lost race. Local miss adds one Redis plane GET. Cold resolution
  can SET the plane for 3600s. Missing valid owners cost 1 user existence R and
  can create SQL `spaces` and `memberships`. Cell enrollment can insert
  `space_heads`. Routing failure gives 503 (`database/directory/router.py:23–25,87–104,125–175`,
  `database/directory/store.py:87–135`, `database/cells/store.py:295–307`,
  `database/users.py:284–287`, `database/redis_db.py:164–179,475–483`).
- E:369,400–402 validates BYOK. No headers costs zero. Otherwise a 30s process
  hit or the 60s subscription-family cache with 1 user R on miss. No heartbeat W.
  Inactive keys are discarded, active mismatch gives 403 after registration and
  before recovery (`utils/byok.py:72–90,239–319`, `database/users.py:393–413`).
- E:407–409 preloads cohorts when configured. Cold ramp, STT cap and membership
  each cost 1R under `rollout_cohorts` with local 30/60/60s lifetimes. Refresh
  can use bounded workers. Shared membership adds one Redis EVAL (TIME/GET)
  on local miss and can save the membership R. On a valid fetched miss one more
  EVAL can SET NX encrypted data for the remaining 60s
  (`config/rollout_cohorts.py:118–120`, `utils/rollout_cohorts.py:34,105–118,160–165,201–210`,
  `utils/rollout/runtime_percent.py:48,367–375`, `utils/stt_cap_cohort.py:18,100–123`,
  `database/rollout_cohorts.py:19–46,261–270`, `database/rollout_membership_cache.py:19–30,76–120`).

**Shared cache accounting.** For each Firestore read-cache family above, bypass
costs only the source read. Enabled lookup costs one Redis script (checks writers,
reads generation/data, can seed generation with SET NX for twice the configured
TTL). A hit avoids the source. A cacheable miss adds at most one conditional
publish script (SET PX for remaining lifetime). Writer contention or Redis error
falls back to source. EVALSHA misses add EVAL. Missing observation time may add
TIME. Writer scopes mark/unmark writers and rotate generation on both sides.
Request memo hits cost zero (`database/fsr_read_cache.py:104–142,173–191,220–285,303–418`).
