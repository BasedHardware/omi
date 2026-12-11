DESIGN: Port the firmware and desktop update routes to one Go API unit whose release-channel decisions are closed, table-tested rules, and which never serves an empty or partial release list as if it were the answer.

Unit `updates`, lane `gp-13-updates`. Python read at `origin/main` `e9e08bd04a0830f85bf77a0f7e02686989cde551` (the files below are byte-identical to `325ade58b06`, the commit the brief was written against). Status of this note: design, written before any Go code. `ETA:` at the end.

## Python behaviour being replaced

Two routers, mounted for the main API role at `backend/app_roles.py:243-244`. 21 routes.

Firmware (`backend/routers/firmware.py`, public, no auth dependency):

| Route | Python | What it decides |
| --- | --- | --- |
| `GET /v2/firmware/latest` | `firmware.py:497-549` | newest eligible release strictly newer than the device's version |
| `GET /v2/firmware/stable` | `firmware.py:552-573` | newest eligible release for the device, any version (rollback path) |
| `GET /v2/firmware/version` | `firmware.py:576-600` | one named published version, ignoring `rollout_percent`, honouring `blocked` |

- Device model to release prefix: `firmware.py:54-68`, `113-123`. Unknown model: 404 `Device not found`.
- Version parse: `firmware.py:71-110`. `v` prefix, NULs stripped, 1 to 3 integer parts padded to 3; a `+build` suffix is accepted only on a strict three-part semver. Unparseable current version on `/latest`: 400 (`firmware.py:521-526`); never treated as 0.0.0.
- Release eligibility: `firmware.py:260-301`. In order: `blocked`, bootloader gate (`207-225`, with the strict declaration check `175-204`), explicit-version bypass, audience (`allow_uid_sha256`, `channels`; `159-172`), `rollout_percent` (`228-234`), cohort bucket = first 8 bytes of SHA-256 of the identifier, big-endian, mod 100 (`firmware.py:300`). The identifier is the device id, else `account:` + SHA-256 of the verified uid (`246-257`). Malformed policy fails closed.
- Candidate filter: `firmware.py:304-372`. Not draft, not prerelease, has `published_at`, tag `^<prefix>_v<n>(.<n>){1,2}$` case-insensitive, parseable `release_firmware_version`; for `/latest` strictly newer than current and `minimum_firmware_required` satisfied (an unparseable minimum is no requirement).
- Ordering: `published_at` string, descending (`firmware.py:548`, `572`, `393`). Python's sort is stable, so ties keep GitHub's order.
- Asset choice: `firmware.py:401-441`. OMI Glass takes the first `.bin`; every other device the first asset whose name contains `ota` (case-insensitive) and ends `.zip`. No asset or no URL: 500 with one of three details.
- The caller's token is verified only when a release needs a uid (`firmware.py:444-481`); an absent or invalid token is "no uid", never an error. The app channel is the `X-Omi-App-Channel` header reduced to `beta`, `store` or `unknown` (`backend/config/app_channel.py:19-22`).

Desktop (`backend/routers/updates.py`):

| Route | Python | Auth in Python |
| --- | --- | --- |
| `GET /v2/desktop/appcast.xml` | `updates.py:825-912` | public |
| `GET /v2/desktop/download/latest` | `updates.py:915-968` | public |
| `GET /v2/desktop/download/beta` | `updates.py:971-982` | public |
| `GET /v2/desktop/update-feed/windows` | `updates.py:985-1029` | public |
| `GET /v2/desktop/download/windows` | `updates.py:1032-1083` | public |
| `GET /v2/desktop/previews/{slug}` | `updates.py:1093-1102` | public |
| `GET /v2/desktop/previews/{slug}/{source_sha}` | `updates.py:1105-1114` | public |
| `GET /v2/desktop/update-policy` | `updates.py:1174-1202` | public |
| `POST /v2/desktop/previews/publish` | `updates.py:1136-1150` | `secret-key` header equals `DESKTOP_PREVIEW_PUBLISH_KEY` (`1122-1125`) |
| `DELETE /v2/desktop/previews/{slug}` | `updates.py:1153-1171` | same |
| `POST /v2/desktop/clear-cache` | `updates.py:1205-1217` | `secret-key` equals `ADMIN_KEY` (`1117-1119`, `backend/utils/admin_key.py:8-15`) |
| `POST /v2/desktop/releases` | `updates.py:1220-1228` | admin key |
| `GET /v2/desktop/releases/{release_id}` | `updates.py:1341-1349` | admin key |
| `POST /v2/desktop/channels/promote` | `updates.py:1352-1381` | admin key |
| `PUT /v2/desktop/beta/admission` | `updates.py:1320-1338` | admin key |
| `POST /v2/desktop/beta/breakglass` | `updates.py:1270-1301` | admin key |
| `POST /v2/desktop/beta/promote-candidate` | `updates.py:1231-1267` | `Authorization: Bearer` equals `BETA_PROMOTION_TOKEN` (`1128-1133`) |
| `POST /v2/desktop/beta/candidates/reserve` | `updates.py:1304-1317` | same |

- Live releases for a platform: `updates.py:608-671`. For each of `stable`, `beta`: the channel pointer (`backend/utils/desktop_update_resolver.py:80-134`: Redis live cache, then Firestore pointer plus manifest, then Redis last-known-good), else the newest legacy GitHub release of that exact channel (`updates.py:470-532`). Stable never falls through to beta. The result is sorted by `published_at` descending.
- Legacy scan: tag suffix `-desktop-cm`, `-<platform>-cm`, `-desktop-auto` or `-<platform>`; tag grammar `updates.py:250-281` (build number optional for Windows only); `isLive` and `channel` from the release body's key-value block, except that a Windows release with no `isLive` key is live and its channel is GitHub's prerelease flag (`updates.py:499-520`).
- Appcast: one item per requested identity's channel (`identity=beta` serves beta only, with the `Omi.Beta.zip` enclosure and `betaEdSignature`; default serves stable only with `Omi.zip`), XML built by hand at `updates.py:768-822`, `Cache-Control: max-age=300`.
- Downloads: an HTML landing page (`backend/desktop_download_page.py:130-262`) with the installer URL. `/download/latest` is strict per channel; `/download/windows` falls back to the other channel with a notice; `/update-feed/windows` falls back beta to stable only.
- Update policy: `backend/database/desktop_update_policy.py:109-135` (one document, normalised, default when absent, inactive, wrong platform or build above the maximum), overlaid by the maintenance notice on macOS (`backend/utils/maintenance_notice.py:190-195`). A read failure returns the default policy (`updates.py:1186-1200`).
- Pointer and manifest writes: `backend/database/desktop_update_channels.py` (manifest contract `.github/scripts/desktop_release_manifest.py:201-279`, transition table `313-329`, pointer builder `331-395`, admission control `139-164`, `176-259`, beta admission transaction `485-534`), previews `backend/database/desktop_previews.py`, break-glass `backend/database/desktop_beta_breakglass.py:78-158`. Beta evidence is read from GitHub at request time (`backend/utils/beta_breakglass_evidence.py:119-327`, `backend/utils/beta_candidate_evidence.py:143-205`).
- Errors from the stores are `ValueError` text reduced to seven fixed details by substring match (`updates.py:50-66`).

Production configuration that decides behaviour (read from the repository, not from a running service): `DESKTOP_UPDATE_POINTERS_MODE=primary` and `DESKTOP_UPDATE_RECONCILE_SAMPLE_RATE=0.01` (`backend/deploy/runtime_env/_base.yaml:265-267`, `394-396`); the read lever `serving_config_cache` is 100 in every prod surface (`backend/deploy/runtime_env/prod.overlay.yaml:64`), so the policy document is cached per process for `FSR_SERVING_CONFIG_TTL_SECONDS` (default 60, `backend/database/fsr_read_cache.py:396-412`). Not read: the values of `GITHUB_TOKEN`, `ADMIN_KEY`, `BETA_PROMOTION_TOKEN`, `DESKTOP_PREVIEW_PUBLISH_KEY`, `BETA_CANDIDATE_MAX_AGE_SECONDS` in any environment, the live flag-store rule `maintenance_notice`, the real GitHub release list, and any production metric.

Policy first stated in Go (routes on `backend/route_policy_legacy_missing_routes.txt:235-242,445`): the three firmware routes, `appcast.xml`, `download/beta`, `download/latest`, `update-policy`, `clear-cache`. The other thirteen have manifest entries and are checked by `apitest.CheckPolicies`.

## Reads

| Store | Path or key | Route(s) |
| --- | --- | --- |
| Redis | `cache:` + base64(`github_releases_omi`), and `…:lkg` (`backend/database/redis_db.py:164-169`) | firmware |
| Redis | `cache:` + base64(`github_releases_desktop`), and `…:lkg` | desktop legacy scan, beta-identity asset lookup |
| Redis | `cache:` + base64(`desktop_update_pointer:macos:{stable,beta}`), and `…:lkg` | desktop macOS |
| Firestore (global) | `desktop_update_channels/macos-{stable,beta}` | desktop macOS reads, promote, admit, break-glass |
| Firestore (global) | `desktop_release_manifests/{release_id}` | same, plus `GET/POST /v2/desktop/releases` |
| Firestore (global) | `desktop_beta_admission/control` | beta routes |
| Firestore (global) | `desktop_beta_breakglass_audits/{sha256(request_id)}` | break-glass |
| Firestore (global) | `desktop_preview_pointers/{slug}`, `desktop_preview_manifests/{slug}:{source_sha}` | preview routes |
| Firestore (global) | `desktop_update_policy/current` | update-policy |
| Flag store | rule `maintenance_notice` | update-policy (macOS) |
| GitHub | `GET api.github.com/repos/BasedHardware/omi/releases?per_page=100&page=N`, up to 20 pages | firmware, desktop |
| GitHub | `releases/tags/{tag}`, `git/ref/tags/{tag}`, `git/tags/{sha}`, `compare/{sha}...main`, release asset downloads | promote-candidate, break-glass rollout |
| Firebase Auth | token verification, only when a release needs a uid | `/v2/firmware/latest` |

No tenant document (`users/{uid}/…`) is read or written by this unit. No bucket, no queue.

## Writes

| Store | Path or key | Written by |
| --- | --- | --- |
| Redis | the release-list keys above: live 300 s, `:lkg` 86 400 s; a failed or empty fetch writes the live key for 60 s | any read that misses |
| Redis | the pointer keys above: live 300 s, `:lkg` 30 days | a macOS read that misses |
| Redis | deletes of the live keys | clear-cache, promote, promote-candidate, break-glass |
| Firestore | `desktop_release_manifests/{id}` create | register, admit, break-glass rollout |
| Firestore | `desktop_update_channels/macos-{stable,beta}` set | promote, admit, break-glass |
| Firestore | `desktop_beta_admission/control` set | reserve, admission, break-glass |
| Firestore | `desktop_beta_breakglass_audits/{id}` create | break-glass |
| Firestore | `desktop_preview_manifests/{id}` create, `desktop_preview_pointers/{slug}` set or delete | preview publish, delist |

## Cost per unit

Per request, cold caches unless stated. "GH" is one GitHub API call.

| Request | Python today | Go design |
| --- | --- | --- |
| firmware, list cached | 1 Redis GET | 1 Redis GET |
| firmware, list cold | 2 GET, up to 20 GH, 2 SET | the same, plus 1 SET for the LKG timestamp |
| firmware, GitHub failing | 2 GET, 1 to 20 GH, 1 SET (60 s negative cache) | 2 GET, at most 1 GH while the breaker is closed and 0 while it is open, 1 SET |
| desktop macOS, pointers cached | 2 GET; with probability 0.01 also the legacy list | 2 GET |
| desktop macOS, pointers cold | 2 GET, 4 Firestore reads, 4 SET | the same |
| desktop windows or linux | 4 GET that cannot hit (pointer live and LKG for two channels) plus the legacy list | the legacy list only |
| update-policy | 1 Firestore read per process per 60 s | 1 Firestore read per replica per 60 s |
| admin write | 2 to 4 Firestore reads, 1 to 4 writes in one transaction, 1 to 2 Redis DEL | the same reads and writes, plus 2 Redis SET (write-through, see U5) |
| promote-candidate | 1 Firestore read, 4 to 5 GH, 2 asset downloads, then the transaction | the same |

No paid call. GitHub's authenticated limit is 5 000 calls an hour for the token; the list fetch is the only call on a public path and it is behind the 300 s cache.

## The production number that would prove it

Not fetched. The claim "no client is ever told 'nothing to offer' because GitHub failed" is proved by `omi_api_requests_total{unit="updates",reason="releases_unavailable"}` being the only growing series during a GitHub outage while `reason="no_candidate"` and `reason="no_releases"` stay at their baseline. The Python-side baseline to compare against is `omi_fallback_total` for `desktop_update_pointer_lkg -> desktop_update_legacy` and the warning log `GitHub releases fetch failed; serving last-known-good cache` (`backend/utils/github_releases.py:90-94`). For the pointer path: `desktop_update_resolution_total{source}` by source (`pointer_cache`, `pointer`, `pointer_lkg`, `legacy_fallback`) should keep its proportions when Go serves.

## Implicit state

| State | Where in Python | Go |
| --- | --- | --- |
| Release-list cache and its last-known-good copy | Redis, `github_releases.py:33-36`, `87-103` | Kept, same keys and JSON so both runtimes share them. The decision "serve live, refresh, serve LKG, or refuse" is the pure rule `rules.PlanReleaseList`. The fetch result is a closed type (`Complete`, `Empty`, `Failed`, `Capped`), so a failed page can no longer be cached as a short list (U1, U2). |
| Age of the last-known-good list | not recorded; the LKG value is a bare list | A sibling key `cache:` + base64(`<key>:lkg:at`) holds the RFC 3339 time of the last complete fetch, written with the LKG. When Go serves the LKG it sets the gauge `omi_updates_release_list_lkg_age_seconds{feed}`. An LKG written by Python has no sibling: age is reported as unknown by the reason `lkg_age_unknown`, never guessed. |
| Process-local policy cache | `fsr_read_cache.serving_config`, per process, 60 s, `desktop_update_policy.py:120` | An explicit single-entry cache in the adapter with the TTL passed in from `b.Env` and the `clock.Clock`; an error never renews or returns an expired entry (same rule). Safe because the policy is advisory and a stale banner for 60 s is the documented contract. |
| Process-local flag snapshot | `utils/omi_flags.snapshot()`, a module global refreshed in the background | A port `Notices.ForEveryone(call)`. This unit does not own the flag store; the adapter behind the port is requested (see Requests). Until it exists the port's default is "no notice", which is Python's behaviour when the store is unconfigured. |
| `random.random()` reconciliation sample | `updates.py:642` | Removed from the request path (U6). |
| `os.getenv` per request | `updates.py:566`, `615`, `1124`, `1130`; `github_releases.py:42`; `beta_candidate_evidence.py:70`, `146` | Read once in `cmd/apid/mount_updates.go` through `b.Env` into a typed config (D10). |
| `datetime.now()` for pointer `updated_at`, admission timestamps, audit `created_at`, candidate freshness, Product Hunt badge window | `desktop_update_channels.py:171`, `393`; `desktop_beta_breakglass.py:185`; `beta_candidate_evidence.py:44-58`; `desktop_download_page.py:117` | `clock.Clock` in the adapter and a `time.Time` argument to every rule. |
| Ordering by `published_at` as a string | `firmware.py:548`, `updates.py:531`, `670` | Kept as a byte-wise string comparison with a stable sort; GitHub always sends `YYYY-MM-DDTHH:MM:SSZ`, and a manifest's `published_at` is validated to end in `Z`. A missing value sorts last, as the empty string does in Python. Stated as rule `rules.NewestFirst`. |
| Stable sort keeping GitHub's order on ties | implicit in `list.sort` | `slices.SortStableFunc`; a table test pins it. |
| Version comparison on padded integer tuples | `firmware.py:103-110`; a four-part version compares as a longer tuple | `rules.FirmwareVersion` is a slice compared element-wise with Python's tuple rule (a shared prefix makes the shorter one smaller). Covered by vector parity. |
| The legacy key-value parser's leniency (first block only, split on `\n` only, later duplicate keys win, `ota_update_steps` and `changelog` become lists) | `github_releases.py:106-137` | Ported exactly as `rules.KeyValues`, including the fact that a list-valued key makes Python's `str(kv[...])` produce a list repr: the Go value type keeps "text" and "list" apart so each consumer states which it reads. Covered by vector parity. |
| A cached pointer written by the other runtime | Python writes `json.dumps(..., default=str)`, so `updated_at` is `str(datetime)` | Go reads both that form and RFC 3339, and writes `YYYY-MM-DDTHH:MM:SS.ffffff+00:00`, which Python's `fromisoformat` reads. |
| A 60 s negative entry written by Python during a mixed ramp | `github_releases.py:95-98` writes the last-good or the empty or partial list under the live key | Go cannot tell a Python-written empty or partial live entry from a real one, so while both runtimes write the same keys U1 and U2 hold only for refreshes Go performs. Stated here so the ramp plan either gives Go its own live key or accepts the 60 s window; the last-known-good key is only ever written from a complete list by both runtimes after U2's Python-side counterpart, which this lane does not change. |
| GitHub's 20-page cap | `github_releases.py:13`, silently truncates | Kept at 20, but reaching it is the outcome `Capped`: served (parity) and counted by reason `release_list_capped` so growth past 2 000 releases is seen before a stable build rolls off. |
| Circuit breaker for GitHub | none | `safehttp.Breakers`, keyed by the releases URL: five consecutive failures open it for 30 s. Process-local by design; its only effect is fewer outbound calls. |
| Missing fields in stored documents | each reader normalises or raises | Stored structs are decoded field by field by pure rules that return a closed error (`rules.ManifestError`, `rules.ControlError`); a document that does not validate is `pointer_invalid`, never a zero value. |

## Crash and race table

No step in this unit touches tenant data, so "a concurrent account deletion" changes nothing in any row: the only per-user input is the hashed uid used for a firmware cohort, computed in memory and never stored. That is stated once here instead of in every row.

| Step | Durable at that point | Who finishes | What a retry sees |
| --- | --- | --- | --- |
| Release-list refresh dies between the GitHub fetch and the Redis writes | nothing new | the next request that misses | a miss; it fetches again |
| Refresh dies after writing the live key and before the LKG key | live list for 300 s; LKG is the previous good list | the next refresh after expiry | correct data; LKG one generation old, its timestamp key equally old, so the age gauge is honest |
| GitHub returns a truncated or non-list page with status 200 | nothing written as good | the next refresh | Go classifies the fetch `Failed` (decode fault) and serves the LKG; Python would cache the short list as good and overwrite the LKG for 24 h (U2) |
| GitHub fails or rate-limits, an LKG exists | live key = LKG for 60 s | the first successful refresh | the last good list, with its age exported |
| GitHub fails, no LKG | nothing | the first successful refresh | `503` with `Retry-After: 60` and reason `releases_unavailable` (U1); Python answers from the partial or empty list |
| Two replicas refresh the same list at once | both write the same keys | either | last writer wins; both values are complete lists, because only `Complete` or `Capped` results are written as good |
| Cache refresh races an admin pointer write: a reader loads the old pointer from Firestore, the admin commits and invalidates, the reader then writes the old pointer to the live and LKG keys | Firestore holds the new pointer; Redis may hold the old one for up to 300 s | the next read after the live key expires re-reads Firestore and overwrites both keys | the stale pointer for at most `LIVE_TTL`; Go narrows the window by writing the committed pointer through to both keys after the commit (U5) and a cached pointer whose `generation` is lower than one this replica has already served is discarded and re-read (rule `rules.AcceptCached`) |
| Admin write commits in Firestore and the cache invalidation fails | the new pointer, in Firestore | the live key's own expiry (300 s) | the committed result: the handler returns success because the transition is durable and repeating it is an idempotent exact retry (`desktop_update_channels.py:355-360`); the failed invalidation is retried once and then reported by reason `cache_invalidate_failed`, which is alertable. Python swallows the Redis error (`redis_db.py:182-186`) |
| Break-glass is set while a client is mid-download | the new pointer and audit record | nobody needs to | the client's in-flight download is of an immutable GitHub asset URL and completes; Sparkle verifies the `edSignature` of what it downloaded. The pointer only decides what the next appcast names. A rollback cannot recall bytes already fetched: that is what `mandatory` and a later build are for |
| Break-glass commits, the process dies before the cache write | pointer, audit, paused admission, all in one transaction | the live key's expiry, or the operator's retry | the retry fails `request was already used` (the audit document exists) which the operator reads as "committed"; the live cache converges within 300 s. The LKG still names the rolled-back release until the first successful pointer read: see U5 |
| Promote-candidate: admission is paused or re-reserved while GitHub evidence is being read | the control generation captured before the evidence read | the transaction's own generation check (`desktop_update_channels.py:505-510`) | `409 Beta candidate promotion conflict`; nothing written |
| Promote-candidate dies after the transaction commits and before the response | manifest and pointer | the caller's retry | an idempotent receipt (`idempotent: true`) and the cache repair repeats |
| Register manifest: two identical requests at once | one manifest | either | the loser's create fails on "already exists"; Go re-reads and returns the stored manifest when it is identical, else `invalid_update_immutable_conflict`. Python does read-then-create outside a transaction and surfaces the loser as an unhandled 500 |
| Preview publish dies mid-transaction | nothing (one transaction) | the caller's retry | the same request succeeds |
| Preview delist of a pointer that is already gone | nothing | — | `deleted: false`, 200 |
| The policy document is unreadable | nothing | the next request after the 60 s entry expires | the default (inactive) policy, reason `policy_store_unavailable` |

Custody: the only thing this unit "hands back" is a channel pointer. A pointer moves only inside a Firestore transaction that read the manifest it points at; an absent manifest, an absent control document or an unreadable pointer is never read as permission (`release manifest does not exist`, `beta admission control is unavailable`, `pointer_invalid`). A cache entry is never evidence for a write.

## Departures from Python

Shared departures D1 to D10 are the contracts' (§11). D1, D2, D5, D7 and D8 have no instance here: no tenant write, no work that outlives the request, no protected field, no paid call, no push handler. Unit departures:

| Id | Python | Go | Why it is healthier | Oracle case |
| --- | --- | --- | --- | --- |
| U1 unavailable-is-not-empty | When every GitHub page fails and there is no LKG, the empty list is cached for 60 s and the routes answer `404 No releases found for the repository` (firmware) or `404 No desktop releases found…` (`github_releases.py:97-98`, `firmware.py:529-530`) | `503 {"detail":"Release information is temporarily unavailable"}`, `Retry-After: 60`, reason `releases_unavailable` | A device or updater that reads 404 as "you are current" stays on old firmware silently; 503 says "ask again" and is alertable | `updates-u1-firmware-latest-upstream-down-no-lkg`, `updates-u1-appcast-upstream-down-no-lkg` |
| U2 partial-is-not-good | A page that fails after earlier pages succeeded yields a partial list that is cached and returned when no LKG exists; a 200 whose body is not a JSON array is treated as an empty last page, so the short list is cached as good for 300 s and replaces the LKG for 24 h (`github_releases.py:54-67`, `87-103`) | Any failed or undecodable page makes the whole fetch `Failed`: nothing is written as good, the LKG is served, else U1 | A release that was on a page GitHub failed to return disappears from the candidate set, so the "newest" offered can be an older build | `updates-u2-firmware-page2-fails-serves-lkg`, `updates-u2-firmware-non-list-page-not-cached` |
| U3 one-reason-per-nothing | "Nothing to offer" has several shapes with no label: four different 404 details, a 400, three 500 details, an empty appcast with 200 | The wire is unchanged; every branch has its own declared reason (`device_unknown`, `current_version_unparseable`, `target_version_unparseable`, `no_releases`, `no_candidate`, `version_not_found`, `asset_missing`, `asset_url_missing`, `no_live_release`, `no_installer`, `no_feed`, `appcast_empty`) | The rate of each branch is a metric; a sudden rise in `no_candidate` after a release is visible | every firmware and desktop "nothing" case carries its reason in `rules`; listed in `ORACLE.md` |
| U4 authenticate-before-decode | FastAPI validates the body and the required `secret-key` header before the handler compares the key, so an unauthenticated caller with a missing header or a malformed body gets `422` (`updates.py:1137`, `1206`, `1221`, `1271`, `1342`, `1353`) | The shell authenticates first: a missing or wrong key is `403 You are not authorized to perform this action` (admin), `403 You are not authorized to publish/delist desktop previews` (preview), `401 Unauthorized` (beta token) whatever the body | No schema detail and no validation work for an unauthenticated caller; one order for every route (contracts §2) | `updates-u4-releases-no-key-bad-body`, `updates-u4-clear-cache-missing-header`, `updates-u4-promote-candidate-no-token-bad-body` |
| U5 pointer-write-through | After a committed pointer transition only the live key is deleted; the 30-day LKG keeps the previous release until the next successful pointer read (`updates.py:1255-1256`, `1292`, `1377-1380`) | After the commit the adapter writes the committed pointer and manifest to both the live and the LKG key | After a rollback the LKG can no longer name the release that was rolled back; the reader-versus-admin race in the table above shrinks | `updates-u5-breakglass-rollback-rewrites-lkg`, `updates-u5-promote-rewrites-lkg` |
| U6 no-sampling-on-the-request-path | 1 % of macOS requests with a pointer also run the legacy GitHub scan to compare pointer and legacy (`updates.py:642-647`, prod rate 0.01) | No random branch. The comparison is the pure rule `rules.PointerMismatches`, run whenever the legacy list was loaded anyway (one channel has no pointer) | A request's cost and outbound calls no longer depend on a hidden random input; the same observation is kept where it is free | `updates-u6-appcast-pointer-hit-no-github-call` |
| U7 non-macos-skips-pointers | For `windows` and `linux` the pointer resolver raises inside its own `try`, logs `pointer_invalid` and reads two Redis keys per channel before the legacy scan (`desktop_update_channels.py:555-556`, `desktop_update_resolver.py:96-120`) | Pointers are macOS-only by rule; other platforms go straight to the legacy scan | Four Redis reads and two warning lines fewer per request; the wire is identical | `updates-u7-windows-feed-no-pointer-reads` (cost) |
| U8 register-is-idempotent-under-race | Read-then-create outside a transaction; the loser of two identical concurrent registrations gets an unhandled 500 (`desktop_update_channels.py:290-302`) | Create, and on "already exists" re-read and compare: identical is `201` with the stored manifest, different is `409 invalid_update_immutable_conflict` | An exact retry is always safe | `updates-u8-register-twice-identical` (sequential form; the concurrent form is a Go adapter test) |
| U9 typed-store-errors | Store failures are `ValueError` text matched by substring to pick one of seven details (`updates.py:50-66`) | The rules return a closed `StoreRefusal` type; a table maps each value to the same seven details | A reworded message can no longer change a status detail; the mapping is exhaustive | every 409 case; the vector file `refusals.json` pins the mapping against Python |
| U10 pointer-without-publication-time | A pointer manifest's `published_at` is read unconditionally although the manifest contract makes it optional (`updates.py:545`, `.github/scripts/desktop_release_manifest.py:60-70`); without it the appcast answers `500 Failed to generate desktop appcast.` and the download routes an unlabelled 500 | The entry's publication time is `published_at`, or `created_at` (required by the contract) when it is absent | A manifest the contract accepts can always be served | `updates-u10-appcast-pointer-without-published-at` |
| U11 closed-query-sets | The query patterns `^(macos|windows|linux)$`, `^(stable|beta)$` and `^(beta|stable)$` accept a value with one final newline, because `$` matches before it (`updates.py:827-828`, `917-919`, `973`, `991`, `1034`, `1176`); the value then flows on as a platform or channel that equals none of the set | A value is in the set or it is `422 string_pattern_mismatch`; `platform`, `channel` and `identity` reach the rules only as members of their closed types | The rules' closed types stay closed, so no branch has to decide what an unknown platform means | `updates-u11-platform-trailing-newline` |

Not a departure, stated so nobody "fixes" it: the app channel header is a client assertion and stays one; `rollout_percent` is ignored for an explicit version; the stable identity never receives beta-channel items; `download/latest` is strict per channel while `download/windows` falls back.

## Subtract: Python not ported

| Python | Evidence | Decision |
| --- | --- | --- |
| `product_hunt_badge_html` (`desktop_download_page.py:105-127`) | Its window closed at `2026-09-04T07:00:00Z` (`:101`); with any clock after that it returns `""`. The module itself says to delete it | Not ported; the landing page renders an empty line where the badge was, byte-identical to Python today |
| `DESKTOP_UPDATE_POINTERS_MODE=legacy` kill switch (`updates.py:615-630`) | Prod value is `primary` (`_base.yaml:265-267`); the flag registry marks it `ops_kill`, `terminal: keep` (`config/feature-flags.yaml:735`) | Ported as typed config, default `primary`. Not dead: it is the documented rollback, so it stays, with one parity case |
| `_record_pointer_mismatches` sampling | live at 1 % | Replaced, see U6 |
| `is_testflight` (`config/app_channel.py:23-25`) | not called by either router | Not ported |
| `notice_for_uid`, `notice_ids`, `as_announcement` (`maintenance_notice.py:134-170`) | used by the announcements unit, not by these routers | Not ported here |
| CLI half of the manifest contract (`desktop_release_manifest.py:282-389`: signatures, file digests, `main`) | never imported by the backend (`backend/desktop_release_manifest.py:30-34` exposes only `validate_manifest` and `ManifestError`) | Not ported; only `validate_manifest` and the canonical digest used by `GET /v2/desktop/releases/{id}` and the audit record |
| `backend/routers/desktop_tts_updates.py` | belongs to the TTS unit (brief) | Not read |

## Decision

Two shapes were sketched.

**A. One service object per Python module** (`FirmwareService`, `DesktopService`, `AdminService`), each holding its ports and doing fetch, decide and render in methods. It mirrors the Python files, so a reviewer can diff side by side, but the decisions stay interleaved with I/O: the release-list fallback, eligibility and the pointer transition would each be testable only through a port double, and the three services would each grow their own cache logic.

**B. Rules own every decision; handlers are a fixed three-step shape** (load facts through ports, call one rule, encode). Chosen. The rules package is where release-channel custody lives, so it has to be readable and testable as tables with no I/O, and `tools/archcheck` then guarantees it stays that way (a `rules` directory imports only a short standard-library list: no `regexp`, no `crypto`, no `net/url`). Consequences accepted: tag and version grammars are hand-written scanners rather than regular expressions, and hashing (cohort bucket, preview identity, digests) happens in the family package, which passes the digest into the rule.

```
internal/api/updates/
  unit.go        Unit(p Ports) apix.Unit
  routes.go      21 apix.Route values with full Policy
  ports.go       Releases, Pointers, Manifests, Previews, Admission, Policies, Notices, Evidence, Tokens
  handlers.go    firmware; handlers_desktop.go; handlers_admin.go (each: decode, ports, rule, encode)
  wire.go        request and response structs with JSON tags; decode/encode
  render.go      appcast XML, landing pages (pure string building, byte-for-byte Python)
  reasons.go     closed Reason set
  rules/         firmware.go version.go keyvalues.go eligibility.go desktop.go resolve.go
                 releaselist.go policy.go manifest.go pointer.go admission.go preview.go
                 breakglass.go evidence.go refusal.go  (+ table tests, + testdata/vectors from Python)
internal/adapters/githubreleases/   list pages, tag/ref/compare reads, asset bytes; httpx + safehttp breaker
internal/adapters/updatesstore/     release-list and pointer caches (redisx), global documents (docstore)
```

Vector parity: `internal/api/updates/rules/testdata/vectors.json` is recorded from the Python functions by `docs/ports/updates/vectors/gen_vectors.py` (run inside the unit-test stubs, no credentials). It pins version parsing and ordering, the key-value parser, eligibility, tag grammars, whole firmware and desktop answers, manifests, pointer transitions, previews, policies and both landing pages.

Types: a `rules.Release` is the subset of a GitHub release the rules read (tag, draft, prerelease, published_at, body, assets); the adapter decodes GitHub JSON into it and re-encodes the raw list for the shared cache untouched, so fields Go does not model survive for Python. `rules.Manifest` is the v1 manifest as a validated value; the adapter's `storedManifest` keeps Python's field names. Ports are split by what they guard, each at most six methods; every context-taking method takes `apix.Call`.

Ports that this lane cannot back with code on `origin/main`, each filed as a request and coded behind the interface until the captain answers: global (non-tenant) Firestore reads and transactions; raw-body HTTP responses for XML and HTML; static shared-secret authentication for the preview key and the beta promotion token read from the `secret-key` and `Authorization` headers; a byte-exact GitHub asset download with an allow-listed redirect; the flag-store notice.

### As built (2026-12-10, on the `apix` type stubs of `origin/go-port/integration` `911abdbeb42`)

The layout above was the plan. What exists differs in these ways, none of which changes a decision:

- Files: `unit.go` holds `Unit(Ports)` and the route table (there is no separate `routes.go`); the handlers are `firmware.go`, `desktop.go` and `misc.go`, each with its wire structs beside its encode function (no `wire.go`); `decode.go` holds the query rules. The landing pages and the appcast XML are in `rules/` (`landing.go`, `appcast.go`), not in a `render.go`.
- Twelve routes are built: the three firmware routes, the eight public desktop routes and `clear-cache`. The nine routes over release documents are not; their rules are (`rules/manifest.go`, `pointer.go`, `admission.go`, `breakglass.go`, `preview.go`), and `rules/evidence.go` was not written.
- Ports as built: `Releases`, `Pointers`, `Previews`, `Policies`, `Notices`. `Tokens` is not needed: the newest-firmware route declares `Auth: [firebase_user, none]`, so the shell verifies a token when one is sent and an absent or unverifiable one is an anonymous caller, which is what `firmware.py:484-494` does by hand. The account is still used only when a release needs it (`rules.NeedsUID`).
- XML and HTML are sent through `apix.Output.Stream` with their `Content-Type`; the admin key is the shell's `admin_key` class.
- A served request carries the shell's reason `ok`, so the labels `appcast_empty`, `lkg_age_unknown`, `release_list_capped` and `policy_store_unavailable` named above are events counted by the adapter (`updatesstore.Event`), not request reasons. `cache_invalidate_failed` is the request reason `cache_clear_failed`.

ETA: 14 hours of lane time for rules, both adapters' `origin/main`-only halves, the corpus `given`/`when` halves and vectors; handlers, the mount file and recorded parity follow within 4 hours of `gp-01-apix` and the harness reaching `origin/go-port/integration`. WAIT: `gp-01-apix`, `wave0-cloud-harness`, captain (`docstore` global files).
