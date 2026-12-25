# Voice proxy Slice 1

This branch stages seven routes from Python at `c3ea45e9fcdc` in
`internal/api/voiceproxy`. All remain unmounted. The paid STT/TTS routes and release
writes stay on Python. See the [cutover notes](requests/slice-1-staging.md) and
[Approval A](requests/key-custody.md).

## Route effects

V1 and V2 are pure reads. V2 uses `docstore.ReadTenant` with an empty relative path
to read the authenticated tenant root in the deletion marker snapshot. V3 is a
mutation and uses a fenced merge. V4 and V5–V7 are reads with cache writes.
A read-only mount requires explicit cache approval and must exclude V3.

The UID routes accept Firebase user or admin-key UID authentication and enforce
the deletion gate. The three public routes need neither. References below are
relative to `backend/`.

| # | Method | Path | Python | Auth | Money / quota / limit gates | Upstream vendor | Payload | Slice |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| V1 | GET | `/v1/tts/voices` | `routers/tts.py:65-70` | uid | none | none | JSON catalogue from `config/assistant_voices.py` | 1 |
| V2 | GET | `/v1/users/voice` | `routers/tts.py:73-75` | uid | none | none | JSON `{voice_id}` | 1 |
| V3 | PATCH | `/v1/users/voice` | `routers/tts.py:78-82` | uid | none | none | JSON in/out | 1 |
| V4 | GET | `/v1/auto/model-pick` | `routers/auto_model.py:99-127` | uid | none per request; at most one successful vendor fetch per process per 24 h | Artificial Analysis `GET /api/v2/data/llms/models` (`auto_model.py:36,65-68`) | JSON | 1 |
| V5 | GET | `/appcast.xml` | `routers/desktop_tts_updates.py:288-296` | public | none | none | `application/xml`, `Cache-Control: max-age=300` | 1 |
| V6 | GET | `/updates/latest` | `routers/desktop_tts_updates.py:299-313` | public | none | none | JSON | 1 |
| V7 | GET | `/download` | `routers/desktop_tts_updates.py:316-325` | public | none | none | 307 redirect | 1 |

## Python behavior

**V1 voices.** Returns `{"voices": [{"id": v, "name": v} for v in ASSISTANT_VOICES], "default_voice_id": "Charon"}`
(`config/assistant_voices.py:3-36`). No reads. The id is unused, but auth and its fences still
apply.

**V2 get voice.** Reads `users/{uid}` once from the data-plane client
(`database/voice_preferences.py:11-16`). A field `assistant_voice_id` that is missing or not in
`ASSISTANT_VOICE_IDS` answers `Charon`. A missing user document also answers `Charon`.

**V3 set voice.** Body `{voice_id: str}` (required; non-string → 422). The value is normalised
the same way: anything not in the catalogue becomes `Charon`, with no 400. One `set(..., merge=True)` of
`assistant_voice_id` on `users/{uid}` (`voice_preferences.py:19-23`). The response echoes the
stored value. The write creates the document if it is absent.

**V4 model pick.** `uid` must be non-blank, or 401 (`auto_model.py:102-103`). A process-global
cache `{provider, ts, detail}` has a 24 h TTL and an `asyncio.Lock` with a double-check
(`auto_model.py:38-39,105-121`).

On a miss, `_fetch_and_score` runs:
- With no `ARTIFICIALANALYSIS_API_KEY`, the pick is `geminiFlashLive` with reason
  `no ARTIFICIALANALYSIS_API_KEY; default to Gemini`.
- Otherwise it makes one GET with a 20 s timeout. The score of each provider is
  `0.65*clamp(q,0,100)/100 + 0.35*clamp(s,0,250)/250`, taken over models whose slug contains
  `gemini-3-5-flash` (`geminiFlashLive`) or `gpt-5` (`gptRealtime2`), rounded to 4 places.
  On a tie, the first key in `PROXY` order wins. No match: `geminiFlashLive` with reason
  `no matching AA models`.

Any exception while the cache is empty stores `geminiFlashLive` with reason
`model scoring fetch failed; default to Gemini`. The response is
`{provider, updated_at: ts, detail, attribution: "https://artificialanalysis.ai/"}`
(`models/auto_model.py`). The cache must be served, not refetched per request: the vendor's
terms require it (`auto_model.py:17-23`).

**V5–V7 release feed.** Shared reader: `desktop_releases` ordered by `build_number`
DESCENDING, streamed (`database/serving_query_reads.py:33-35`). Each document is validated as
`ReleaseInfo` (`desktop_tts_updates.py:54-64`), and a document that fails validation is
silently skipped (`:140-147`).

- **V5** keeps, for each channel, the first release with `is_live`. The channel is `channel` or
  `"staging"` (`:91-92`). The XML is built by `_appcast_xml` (`:103-137`):
  - Every interpolated value is escaped.
  - The changelog becomes `<ul><li>…</li></ul>`, or `<p>Bug fixes and improvements.</p>` when
    empty, inside CDATA, with `]]>` split.
  - `sparkle:os` is the raw `platform` query (default `macos`), escaped.
  - `<sparkle:channel>` is emitted when `channel != "stable"`. That includes a stored null,
    which is emitted as `staging`.
  - `<sparkle:criticalUpdate />` is emitted when `is_critical`.

  A read failure answers 503 `text/plain` "Desktop update feed is temporarily unavailable".
- **V6** answers the first release with `is_live and channel == "stable"` (a stored null is
  *not* stable here) as `{version, build_number, download_url, is_critical}`. A read failure is
  500 "Failed to fetch releases". No such release is 404 "No live releases found".
- **V7** picks the same release and answers a 307 to `manual_download_url` (stripped) if it is
  non-blank. Otherwise a `download_url` ending in `/Omi.zip` is rewritten to `.../Omi.dmg`, and
  any other `download_url` is used unchanged (`:95-100`). Errors are as for V6.

This feed is separate from `/v2/desktop/appcast.xml`, which belongs to the `updates` unit.

## Go behavior to review before cutover

- PATCH accepts up to 1 MiB. A larger body gets 413 before any write.
- V4 serializes refreshes and measures age from the attempt start. A failed
  warm refresh keeps the original response and delays another attempt until
  more than 24 hours have elapsed. Python retries on the next stale request.
- V5–V7 share a 60-second process cache. A failed refresh serves the last
  complete snapshot, including an empty one. Without a snapshot each route
  returns its Python error and the next request retries immediately. A new
  release or channel change can take up to 60 seconds to appear.

## Implicit state

The voice catalogue and default are static. Firestore owns the voice preference
and release records. Python keeps the model pick and refresh lock in memory.
Go also caches the release feed. Each process has its own caches and locks,
so restarting a process loses its snapshots and refresh timers.

## Crash and race table

| Operation | Crash or concurrent request | Recovery |
| --- | --- | --- |
| V1–V2 catalogue and preference reads | A preference can change after the tenant snapshot. | Retry reads the current value under the deletion fence. |
| V3 preference merge | A crash after commit can lose the reply. Concurrent merges to the same field leave the last committed voice. | Read back the preference. Repeating the same merge is safe in isolation but can overwrite a later choice. |
| V4 model pick, subject to Approval A | Concurrent requests share a refresh within one process. A crash after fetching can lose the result. | A cold process can fetch again. A warm failure retains the previous pick and delays retry as described above. |
| V5–V7 release reads | The three routes share a refresh. Publication can race a cached read. | A restart forces a fresh read. A failed refresh can serve only a complete previous snapshot, if available. |
