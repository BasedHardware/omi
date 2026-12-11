# Request: register speakers Slice 1

To: `gp-00-captain`. From: `gp-44-speech-speakers`. Blocks: Slice 1 mounts (DESIGN §1 and §2).

## What

Nine routes, as draft mounts in `apid`, behind the shell's deletion gate. At `dd00a6c55f0`, 6 of them have a row in
`backend/route_policy_manifest.yaml` and register first:

- `GET /v3/speech-profile/status`.
- `GET /v1/speaker-tag-prompts/ignored-voices`, `GET /v1/users/voice-profile-settings`.
- `POST /v1/speaker-tag-prompts/shown`, `POST /v1/speaker-tag-prompts/dismiss`,
  `PATCH /v1/users/people/{person_id}/pinned`.

The other 3 register once their rows land (item 5):

- `GET /v3/speech-profile`, `GET /v4/speech-profile`, `GET /v3/speech-profile/expand`.

`GET /v3/speech-profile/stt-availability` is not in the list: it stays Python (DESIGN §6).

## Ask

1. **Policy from the manifest.** Each route's `apix.Policy` is copied from its `backend/route_policy_manifest.yaml`
   row with `review_status: reviewed`. The copied fields are auth mechanisms, limiter name, subject and outage mode,
   timeout class, surface, and data domain (DESIGN rule P1). A route without such a row registers after the row lands
   in Python, not before.
2. **A speech-profiles object port.** It covers `Exists`, `List(prefix)` and `SignGET(path, 60 min)` over
   `BUCKET_SPEECH_PROFILES`, with IAM `signBlob` signing and the shared Redis cache `urls:{path}` (TTL 3599 s,
   `backend/database/redis_db.py:508-516`). An unconfigured bucket answers `false`, `null` or `[]`.
3. **Parity fixtures** for DESIGN §7 cases 1–7, with the GCS and IAM fakes the recorder needs. A signed URL is compared
   by shape (host, path, `X-Goog-Expires=3600`), not by signature.
4. **Product telemetry.** `POST /v1/speaker-tag-prompts/shown` emits `Speaker Tag Prompts Shown` only when
   `set_shown` is true (`backend/utils/speaker_tag_prompts/service.py:521`), after commit, through the shared
   product-event sink.
5. **Manifest rows for three routes.** Add reviewed rows to `backend/route_policy_manifest.yaml` for
   `GET /v3/speech-profile`, `GET /v4/speech-profile` and `GET /v3/speech-profile/expand`, matching the rows of the
   other speech-profile routes (auth, limiter, timeout class, surface, data domain). Each Go mount follows its row.

## Why

Slice 1 reads voice-profile metadata and writes only pacing and pin metadata. It needs no ML call, no voice-object write
and no speaker-authority writer. Without item 2, four of the routes have no reader.
