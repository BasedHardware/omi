DESIGN: Port the 10 speaker read and metadata routes (Slice 1) behind the shell's deletion fence first; 9 of them are Go candidates and the STT preflight stays Python. The 9 biometric routes (Slice 2) stay Python until four gates hold: an independent Opus `DESIGN: OK`, the Python speaker-learning sweeper, Go twins of the speaker-authority writers, and a frozen speech-profile status contract. In Go, a voice object is written or deleted only through a durable, fenced intent.

# speakers: speech profile, speaker labels, tag prompts, people pin

Lane `gp-44-speech-speakers`, Wave 4, **design only**. This document contains no Go code and no Python change. No
slice is authorized until the Pipeline goal owner records `DESIGN: OK`. Slice 2 also needs an independent Opus
`DESIGN: OK` (§4, gate S2-G1).

- Python read at `origin/main` `dd00a6c55f0f346bbf5455b04c7219b6acee01a6`. Every `path:line` below is at that commit and
  relative to `backend/`, unless prefixed `backend-go/`.
- Branch base: `origin/go-port/integration` `f310f4d4638fcf73928501fa81200e942e4993c4` (Round 11).
- No production configuration or data was read. Every lever value below is the source default.
- `SECURITY-FINDING: count=10 (redacted — see private tracker SCA-8351)`.

Related units: `account-lifecycle` (deletion fence G2, wipe order G3, rule G3.1/G3.2), `conversations-write` (speaker
assignment R8–R11 and `requests/speaker-learning-dispatch.md`), `user-content` (people CRUD; person and speech-sample
DELETE are in its Slice B), `cmd/pushd` (`speakerLearner`, shadow only).

## 1. Inventory (19 routes)

All 19 routes are mounted by `app_roles.py:222-225`. Every route authenticates with `auth.get_current_user_uid`
(`utils/other/endpoints.py`), so in Go each one declares `Auth: [AuthFirebaseUser, AuthAdminKeyUID]` and
`Deletion: GateEnforced`. None of them is `GateOpen`.

Scope codes:

- **FR / FW**: Firestore read / write.
- **GR / GW**: GCS read, list or sign / GCS write or delete.
- **RD**: Redis.
- **ML**: hosted VAD, speaker embedding or STT verification.
- **LH**: Python runs the write under the legal-hold / destructive-gate fence (`external_write_fence`,
  `database/legal_holds.py:995`, or the account gate that `assign_conversation_speaker` takes).

Every route's limiter is per the manifest row (P1); no row below states a limiter value.

| # | Method and path | Python | Scope | Slice | What it does |
| --- | --- | --- | --- | --- | --- |
| S1 | `GET /v3/speech-profile` | `routers/speech_profile.py:63-65` → `utils/other/storage.py:363-371` | GR | 1 (frozen) | `{has_profile}` = whether `{uid}/speech_profile.wav` exists in `BUCKET_SPEECH_PROFILES`. No age cutoff. An unconfigured bucket gives `false` |
| S2 | `GET /v3/speech-profile/stt-availability` | `speech_profile.py:68-75` → `utils/stt/streaming.py:335-342` | none (process state) | 1, **stays Python** | `{available}` from the serving pod's own STT circuit breaker. Go cannot observe that state (§6) |
| S3 | `GET /v4/speech-profile` | `speech_profile.py:78-80` → `storage.py:374-388`, `:2424-2437` | GR, RD | 1 | `{url}`: a 60-minute V4 signed GET URL for the profile object, or `null`. The signed URL is cached in Redis as `urls:{path}` (`database/redis_db.py:508-516`) |
| S4 | `GET /v3/speech-profile/status` | `speech_profile.py:83-100` | GR, RD | 1 (frozen) | `{has_profile, duration_seconds, sample_count, url}` (§3 B6) |
| S5 | `POST /v3/upload-audio` (multipart `file`) | `speech_profile.py:111-174` | ML, FW (root), GW, RD, LH | 2 | owner enrollment (§3 B1, B6). Validation: not a WAV → `400`; not 16 kHz → `400`; outside 5–180 s → `400`; VAD finds no speech → `400`. Embedding failure → `503`; embedding store failure → `503`. Then the profile object is overwritten and the Redis duration is set. Returns `{url}` |
| S6 | `DELETE /v3/speech-profile/expand?memory_id&segment_idx[&person_id]` | `speech_profile.py:182-200` → `storage.py:391-399,424-431`, `utils/speech_profile_deletion.py:4-27`, `database/users.py:1407-1435` | FR, FW, GW | 2 | deletes one extra sample. With `person_id` (`'null'` means none), it also retracts the person's teaching profile when the deleted sample's conversation taught it, then deletes the removed sample objects |
| S7 | `GET /v3/speech-profile/expand[?person_id]` | `speech_profile.py:203-207` → `storage.py:402-418,480-494` | GR, RD | 1 | list of 60-minute signed URLs under `{uid}/additional_profile_recordings/`, or under `{uid}/people_profiles/{person_id}/` |
| S8 | `POST /v1/conversations/{conversation_id}/speakers/{speaker_id}/reject` body `{segment_ids, kind, person_id}` | `routers/speaker_labels.py:45-123` → `database/conversations.py:5133`, `utils/ignored_voice_markers.py:23,88` | FR, FW, GW, LH | 2 | a manual rejection through the shared assignment transaction. It then reconciles the ignored-voice marker and deletes the superseded sample objects after the response. Errors: `422`/`400` for an invalid id (`:24-42`), `404`, `402` for a paid lock, `409` for a conflict or a busy gate, `500` |
| S9 | `GET /v1/users/people/{person_id}/voice-matches` | `speaker_labels.py:126-145` → `utils/speaker_voice_matches.py:39-42,209-258` | FR, GR | 2 (read-only, biometric) | at most 5 matches from at most 25 conversations in the last 30 days, within a 3 s budget. It decrypts each conversation's speaker-embedding cache (`storage.py:1931-1943`) and scores it against the person's usable voiceprint, using auto-enroll pool authority |
| S10 | `GET /v1/speaker-tag-prompts?owner_excerpt` | `routers/speaker_tag_prompts.py:45-51` → `utils/speaker_tag_prompts/service.py:346-503` | FR, FW, GR, ML, RD | 2 | **not a pure read**. It runs STT verification of candidate clips (Redis verdict cache `speaker_tag_clip_v2:<sha256>`, 12 h valid / 5 min error) and owner-evidence embedding, both within an 8 s budget. It claims an owner-confirmation binding on a conversation in a transaction (`database/owner_confirmation.py:15-85`) and stamps `last_empty_check_at` (`database/voice_profiles.py:111-113`). Limiter: per the manifest row (P1) |
| S11 | `POST /v1/speaker-tag-prompts/shown` body `{prompt_ids, set_shown}` | `speaker_tag_prompts.py:54-59` → `service.py:506-528` | FR, FW | 1 (metadata) | when `set_shown` is true, a state transaction (`voice_profiles.py:84-108`); up to 30 conversation reads in 48 h and one `shown` transaction per matching owner binding; when `set_shown` is true, a product event (`service.py:521-527`). Returns `{first_time}` (`false` when `set_shown` is false) |
| S12 | `POST /v1/speaker-tag-prompts/dismiss` | `speaker_tag_prompts.py:62-66` → `voice_profiles.py:116-133` | FR, FW | 1 (metadata) | dismissal-streak transaction. Answers `204` |
| S13 | `POST /v1/speaker-tag-prompts/answer` | `speaker_tag_prompts.py:69-96` → `service.py:644-935` | FR, FW, ML (after response), GW (after response), LH | 2 | the assignment transaction (may create a person). It writes ignored-voice markers and a prompt-answered stamp, then runs owner or person learning after the response. Errors: `503` for a busy gate, `400`, `409` for stale, `404`, `402`. Limiter: per the manifest row (P1) |
| S14 | `GET /v1/speaker-tag-prompts/clip?conversation_id&start&end[&prompt_id&evidence_id]` | `speaker_tag_prompts.py:99-145` → `utils/speaker_tag_prompts/clips.py:56`, `service.py:164-233` | FR, FW, GR, ML, RD | 2 | at most 12 s of the owner's stored audio as base64 WAV, after STT verification. A bound owner excerpt writes a `played` receipt transaction. Limiter: per the manifest row (P1) |
| S15 | `GET /v1/speaker-tag-prompts/ignored-voices` | `speaker_tag_prompts.py:148-153` → `service.py:945-969` | FR | 1 | the state document plus the referenced conversations (at most 200 markers in, at most 50 voices out), newest first. A conversation is listed only when `is_visible_conversation` (`database/conversations.py:1153`, default flags, via `get_conversations_by_id_without_photos`) keeps it: deleted, discarded and recording conversations are skipped, as are failed ones (`service.py:950-956`) |
| S16 | `DELETE /v1/speaker-tag-prompts/ignored-voices/{conversation_id}/{speaker_id}` | `speaker_tag_prompts.py:156-165` → `service.py:972-975`, `voice_profiles.py:349-462` | FR, FW | 2 | one transaction that removes the marker, forgets the answered prompt ids, and rewrites the conversation's manual-assignment receipt. `404` when absent |
| S17 | `GET /v1/users/voice-profile-settings` | `speaker_tag_prompts.py:168-170` → `voice_profiles.py:44-46` | FR (root) | 1 | `{speaker_tag_prompts_enabled, save_other_voice_profiles}`. Both default to `true` (`voice_profiles.py:15-18`) |
| S18 | `PATCH /v1/users/voice-profile-settings` | `speaker_tag_prompts.py:173-176` → `service.py:537-550`, `voice_profiles.py:55-61`, `database/speaker_auto_enroll.py:208-283` | FR, FW (root, people, recurring voices), LH | 2 (consent) | the consent write. It bumps `speaker_auto_enroll_privacy_version`. On opt-out it clears the auto-enroll pools and indexes in the same transaction, then scrubs recurring-voice transcripts. It emits a product event |
| S19 | `PATCH /v1/users/people/{person_id}/pinned?value` | `routers/people.py:12-21` → `database/people.py:39-73,129-132` | FR, FW | 1 (metadata) | person transaction: `pinned`/`pinned_at`/`updated_at`/`revision`, plus the `people_meta/generation` bump; an unchanged value writes nothing. The route passes no `mutation_id` (`routers/people.py:15`), so the transaction reads and writes no port-mutation receipt (`database/folders.py:58-80`). Returns the person, or `404` |

**Slice 1: read, list and metadata (10).** S1, S3, S4, S7, S15 and S17 read. S11, S12 and S19 write metadata only:
pacing state, owner-binding `shown` stamps and the pin flag. S2 stays Python (§6).
**Slice 2: biometric writes, uploads and speaker-learning mutations (9).** S5, S6, S8, S9, S10, S13, S14, S16, S18.
S9, S10 and S14 are reads or GETs, but they are in Slice 2 for two reasons:

- They consume voiceprints or the owner's audio, through the auto-enroll pool authority, embeddings and clip decoding.
- S10 and S14 also write owner-confirmation receipts.

### Go route policy (rule P1)

Each Go `Policy` (`backend-go/internal/platform/apix/policy.go:7-27`) is copied from the route's
`backend/route_policy_manifest.yaml` row with `review_status: reviewed`. The fields copied are auth mechanisms, limiter
name, key subject and outage mode, timeout class, surface, and data domain. A route registers in Go only when that row
exists. A limiter change is made in the Python manifest and limiter config first, then mirrored. Go mounts exactly the
limiter its manifest row names (`policy.go:127`: two routes naming one counter share it). `MaxBodyBytes` is 50 MiB
for S5 (`utils/multipart.py:26`), `BodyNone` for GET and DELETE, and the request-model bound for the JSON bodies.

**Manifest coverage at `dd00a6c55f0`.** 6 of the 9 Slice 1 Go candidates have a row in `route_policy_manifest.yaml`:
S4, S11, S12, S15, S17 and S19. Under P1 those 6 register first. S1 `GET /v3/speech-profile`, S3
`GET /v4/speech-profile` and S7 `GET /v3/speech-profile/expand` have no row yet; each registers once its reviewed row
lands in Python (`requests/slice-1-registration.md` item 5).

## 2. What Slice 1 needs

| Need | Routes | Contract |
| --- | --- | --- |
| Speech-profiles object reader | S1, S3, S4, S7 | a port over `BUCKET_SPEECH_PROFILES` with `Exists(path)`, `List(prefix)` and `SignGET(path, 60 min)`. A missing bucket config answers like Python: `false`, `null` or `[]`. Paths are built exactly as Python builds them |
| Signed-URL cache | S3, S4, S7 | reads and writes Redis `urls:{object path}` with TTL `ttl - 1` s, exactly as `redis_db.py:508-516`, so both runtimes share one signature per object per hour. IAM `signBlob` is called only on a cache miss. A cache read error is not fail-open: `get_cached_signed_url` is a bare `r.get` (`redis_db.py:512-516`), so S3, S4 and S7 answer `500` on a Redis read error, as Python does. S4's duration read below stays fail-open |
| Duration reader | S4 | Redis `GET users:{uid}:speech_profile_duration`. A read failure gives `0.0` (Python's fail-open `None` → `or 0.0`, `speech_profile.py:97`) |
| Root and state readers | S15, S17 | `FencedRead` of `users/{uid}` (S17) and `users/{uid}/speaker_tag_prompts/state` plus a conversation `getAll` (S15) |
| Metadata writers | S11, S12, S19 | `Fenced` transactions. S19 reuses `user-content`'s `bumpPeople` (`backend-go/internal/adapters/usercontentstore/people.go:220`) and writes no port-mutation receipt, as Python passes no `mutation_id` |
| Product telemetry | S11 | the same event name and properties (`Speaker Tag Prompts Shown`, `{prompt_count, first_time}`), only when `set_shown` is true (`service.py:521`) and only after commit |

S4 takes `sample_count` from the same signed-URL list S7 builds (`speech_profile.py:98`), through the shared cache, so
its Redis and signing behaviour matches Python's call for call.

## 3. Biometric and custody invariants (Go rules)

These rules bind every Go writer in this unit. Slice 1 touches only B2, B3 and B6.

### B1 Voice objects are never orphaned

A **voice object** is any object under `{uid}/` in `BUCKET_SPEECH_PROFILES`:

- `speech_profile.wav`.
- `additional_profile_recordings/*`.
- `people_profiles/{person_id}/*`.

An object is **orphaned** when no Firestore record references it and no durable intent will delete it, or when it
exists for an account whose deletion marker is `completed`.

1. **Intent before object.** A Go GCS voice write or delete is preceded by a durable intent, committed in the same
   `Fenced` transaction that changes the referencing record:
   - Conversation-scoped intents (S6 with a person, S8, S13, S16) go in that conversation's
     `users/{uid}/speaker_learning_jobs/{conversation_id}` ledger document (`database/speaker_learning_jobs.py:1-10`,
     `conversations-write/requests/speaker-learning-dispatch.md`).
   - Profile-scoped intents (S5, and S6 without a person) go in `users/{uid}/voice_object_intents/{intent_id}`.
   - Each intent names the bucket, the path, the expected generation precondition, its kind (`upload` or `delete`), a
     state, a lease and `created_at`. Both stores sit under `users/{uid}`, so wipe step 14 erases them with the
     subtree.
2. **Reference removal before deletion.** A delete commits the reference change and the delete intent together, then
   deletes the object with `ifGenerationMatch`. `NotFound` counts as done. A crash leaves an unreferenced object with
   a live intent, never a reference to a missing object.
3. **Embedding before profile object (S5).** Every Go write is `Fenced`. The order is: validate, VAD and embed
   (outside any transaction); then a `Fenced` commit of the embedding fields plus an `upload` intent; then the GCS
   write; then a `Fenced` commit that closes the intent (the order of `speech_profile.py:160-168`). A new profile
   object is never live without a matching embedding.
4. **Check after write.** After every voice-object write, Go re-reads `account_deletions/{uid}`
   (`account-lifecycle` G3.2). If the marker blocks, Go deletes the object it wrote (by generation), closes the
   intent, and answers the gate response.
5. **No after-response work.** Go runs no work after the response (`conversations-write` D2). Learning passes and
   object deletes are intents that the Python sweeper claims (gate S2-G2). A Go route never calls the embedding or
   VAD service after it has answered.
6. **Legal hold.** A delete intent runs only through an executor that acquires the account's legal-hold
   destructive gate, as Python's executors do. An account under legal hold keeps its voice objects until release.

### B2 Fencing

- Every Go write is `Fenced`: it runs inside `docstore.Fenced`, and every Go read of tenant data is inside
  `FencedRead` (`account-lifecycle` G2.1, G2.4).
- Go never writes `account_deletions/{uid}` (`account-lifecycle` G2.3).
- Every Go write of S5, S8, S13, S16 and S18 also reads the legal-hold deletion gate `legal_hold_deletion_gates/{uid}`
  in the same transaction. A live destructive gate answers with the route's Python status code: S8 `409`, S13 `503`
  (`account_gate_http`), and S5, S16, S18 as their Python handlers answer. Until that read has a Go twin with a
  cross-runtime test, those routes stay Python.

### B3 Root `users/{uid}` contention (`SCA-6131`)

- Slice 1 never writes the root document. S17 reads it once.
- In Slice 2, Go writes the root document only from S5 (the `speaker_embedding`, `speaker_embedding_updated_at`
  fields) and S18 (consent fields and their privacy cascade).
- Each root write is a field-scoped update inside `FencedLimited` with at most 5 attempts. It is never a whole-document
  `set`.
- No GCS, ML or HTTP call runs inside a transaction that holds the root document.
- No new root field is introduced. A counter or marker that changes per request goes in a subcollection document
  (S11 and S12 already write `speaker_tag_prompts/state`, not the root).
- The owner-voice pooling writer (`voice_profiles.py:158-213`) stays Python.

### B4 Consent

- **Non-owner voices.** Consent is read in the publishing transaction. Any non-owner voiceprint, sample object or
  pool contribution is published in a transaction that reads `users/{uid}.save_other_voice_profiles` (default
  `true`), `private_cloud_sync_enabled` and the auto-enroll pool's `speaker_auto_enroll_privacy_version`
  (`database/users.py:1332-1348`, `database/speaker_auto_enroll.py:47-71`).
- **Tag prompts.** `speaker_tag_prompts_enabled = false` answers S10 with `status: disabled`
  (`service.py:350-352`) and creates nothing.
- **Owner excerpts** never grant enrollment consent (`service.py:1-6`). An owner-check answer never teaches.
- **Opt-out (S18)** is one transaction with three effects: the consent fields, a privacy-version increment, and the
  removal of the auto-enroll pool fields and indexes for every indexed person (`speaker_auto_enroll.py:219-275`). A
  learning job that began under the old version fails its version check at publication.

### B5 Erasure completeness

**Rule.** Every per-uid store Go writes in this unit, caches included, is erased by the account wipe, under
`account-lifecycle` rule G3.1. Each one has an emulator case (`sp-wipe-<store>`, §7) that runs before the first Go
writer of that store merges.

**Bounded-TTL caches.** A per-uid cache whose every entry carries a TTL of at most one hour is verified under the
general per-uid store gate: its `sp-wipe-<store>` case passes when, after the wipe reaches `completed`, no entry for the
uid outlives its TTL. Such a cache does not gate a Slice 1 reader (S3, S4, S7) on its own.

The stores, by the Go writer they are pinned before:

- **Slice 1:**
  - `users/{uid}/speaker_tag_prompts/state`.
  - `users/{uid}/conversations/{id}.owner_confirmation_prompt`.
  - `users/{uid}/people/{id}`.
  - `users/{uid}/people_meta/generation`.
  - Every per-uid store, caches included, that a Slice 1 route writes.
- **Slice 2:**
  - Root speaker fields.
  - `voice_object_intents`.
  - `speaker_learning_jobs`.
  - Every voice object under `{uid}/` (wipe step 10, `delete_all_user_storage_objects`, `storage.py:248-266`).
  - Every per-uid store, caches included, that a Slice 2 route writes.

### B6 Frozen `/v3/speech-profile` status contract

The status derivation below is frozen. No Go writer of the profile object, the owner embedding, or the duration key
merges until parity cases pin this contract in both runtimes (gate S2-G4).

| Field | Value |
| --- | --- |
| `has_profile` (S1, S4) | `{uid}/speech_profile.wav` exists. There is no age cutoff (`storage.py:363-371`) |
| `duration_seconds` | when `has_profile`: the Redis value, else `0.0`; when not `has_profile`: `0.0` (`speech_profile.py:92-97`). Written as VAD-trimmed container duration **+ 5 s** (`:148-150`), only after the profile object is stored (`:168-171`) |
| `sample_count` | the number of objects under `{uid}/additional_profile_recordings/` |
| `url` | a 60-minute signed GET URL or `null` |

## 4. Slice 2 gates

Each Slice 2 route stays Python until **all** of these hold for it:

| Gate | Holds when | Routes |
| --- | --- | --- |
| S2-G1 Opus review | an independent Opus custody review records `DESIGN: OK` on §3 B1–B5 and §5 | all of Slice 2 |
| S2-G2 speaker-learning sweeper | a Python sweeper claims due, unleased `speaker_learning_jobs` rows and `voice_object_intents` (`requests/speaker-learning-sweeper.md`). The `conversations-write` answer to `speaker-learning-dispatch` is still `Status: open`. `cmd/pushd`'s `speakerLearner` stays the shadow sink (`backend-go/cmd/pushd/ports.go:87`, README step 5) until then | S5, S6, S8, S13, S16 |
| S2-G3 authority twins | Go twins of `revoke_person` (`speaker_auto_enroll.py:352-387`), `utils/speakers/person_pool.py` (`retract_profile` `:134`, `remove_sample` `:157`, `pool_profile` `:75`), `update_privacy` (`:208-283`), `retract_conversation` (`:286-349`) and the owner and person teaching authority checks (`database/speaker_profile_authority.py`) each pass a cross-runtime emulator test. The alternative is that each route calls the Python writer as a callee (`requests/speaker-authority-twins.md`) | S6, S8, S9, S13, S16, S18 |
| S2-G4 frozen status | §3 B6 parity cases are green on both runtimes | S5, S6 |
| S2-G5 shell fences | `account-lifecycle` G1 evidence filed, and the legal-hold gate read of §3 B2 ported | all of Slice 2 |

S9, S10 and S14 also need ports that only Python has today:

- the per-uid audio key, to decrypt speaker-embedding caches and stored chunks (`storage.py:1937-1943`, `clips.py:100`);
- STT sample verification (`utils/speaker_sample.py`);
- the hosted speaker-embedding client (`utils/stt/speaker_embedding.py:97-133`, `HOSTED_SPEAKER_EMBEDDING_API_URL`).

Recommendation: Wave 4 serves Slice 1 only. Slice 2 is re-scoped once S2-G2 and S2-G3 have owners and dates.

## 5. Cost, implicit state, crash and race

### Cost per request (Python today, from code; Go Slice 1 adds the gate's 1 marker read)

| Route | Firestore | GCS / IAM | Redis | Hosted services |
| --- | --- | --- | --- | --- |
| S1 | 0 | 1 object GET (metadata) | 0 | 0 |
| S3 | 0 | 1 metadata GET + 1 `signBlob` on cache miss | 1 GET (+1 SET on miss) | 0 |
| S4 | 0 | 2 metadata GETs, 1 list, N+1 `signBlob` on misses | 1 + (N+1) | 0 |
| S7 | 0 | 1 list + N `signBlob` on misses | N | 0 |
| S11 | 1 transaction (1 read, 1 write) when `set_shown` + ≤30 conversation reads + 1 transaction per matching binding | 0 | 0 | 1 product event when `set_shown` |
| S12 | 1 read, 1 write | 0 | 0 | 0 |
| S15 | 1 + ≤200 conversation reads (getAll) | 0 | 0 | 0 |
| S17 | 1 root read | 0 | 0 | 0 |
| S19 | 1 read (person), 2 writes (person, generation); 0 writes for an unchanged value | 0 | 0 | 0 |
| S5 | 1 root update; fence: 2 reads | ≤50 MiB upload | 1 SET | 1 VAD call (30 s read timeout), 1 embedding call (300 s timeout) |
| S6 | 1 person read + 1 transaction (1 read, 2 writes) | 1–2 metadata GETs + 1 + K deletes | 0 | 0 |
| S8, S13 | 1 assignment transaction (conversation, receipt, people, ledger, generation) + marker transactions | after response: sample download/upload and deletes | verdict cache | after response: 1 embedding call + 1 STT verification per learning job |
| S9 | ≈6 reads + ≤25 conversation rows + all people | ≤25 encrypted-cache downloads | 0 | 0 (cosine in process) |
| S10 | root + state + ≤30 conversations + all people + 1 claim transaction per owner check | chunk downloads for each verified clip | 1 GET/SET per clip verdict | ≤1 STT verification per uncached clip + owner embedding, within 8 s |
| S14 | 1 conversation read + optional `played` transaction | ≤12 s of chunk downloads | 1 GET/SET | ≤1 STT verification when uncached |
| S16 | 1 transaction: state, conversation, receipt rewrite | 0 | 0 | 0 |
| S18 | 1 transaction: root + ≤400 indexed people (`utils/speakers/auto_enroll.py:25`) + recurring-voice profiles; then a transcript scrub when the recurring index existed | 0 | 0 | 1 product event |

### Implicit state

| State | Kind | Writer | Reader | TTL / bound |
| --- | --- | --- | --- | --- |
| `{uid}/speech_profile.wav` | GCS, WAV | S5 | S1, S3, S4, listen pipeline | until replaced or wiped |
| `{uid}/additional_profile_recordings/*`, `{uid}/people_profiles/{pid}/*` | GCS | learning jobs (`storage.py:444-468`), S6 deletes | S7, S4, people signing, matching | until deleted or wiped |
| `users/{uid}.speaker_embedding`, `speaker_embedding_updated_at`, `speaker_embedding_base`, `owner_voice_confirmations` (≤5), `owner_voice_pooled_at` | Firestore root | S5, owner learning | live and sync matching, S9, S10 | none |
| `users/{uid}.save_other_voice_profiles`, `speaker_tag_prompts_enabled`, `speaker_auto_enroll_privacy_version`, `speaker_auto_enroll_people`, `speaker_auto_enroll_authority`, `speaker_recurring_voices` | Firestore root | S18 (`update_privacy`) | every teaching path | none |
| `users/{uid}/people/{pid}` voice fields (`speech_samples`, `speech_sample_transcripts`, `speaker_embedding`, `speech_sample_source`, `person_voice_confirmations`, `person_voice_base`, `speaker_auto_enroll_pool`, `speaker_auto_enroll_revoked`, `pinned`, `revision`) | Firestore | S6, S19, learning, S18 | matching, S9, S10 | none |
| `users/{uid}/people_meta/generation` | Firestore counter | every people mutation, same commit (`database/people_generation.py:17-19`) | People readers' cache fence | none |
| `users/{uid}/speaker_tag_prompts/state` | Firestore | S10, S11, S12, S13, S16 | S10, S15, S9 | `answered` pruned at 7 days; `ignored_voices` ≤200 |
| `users/{uid}/conversations/{id}.owner_confirmation_prompt` | Firestore field | S10 claim, S11 `shown`, S14 `played`, S13 skip | S14, S13 | one per conversation |
| `users/{uid}/speaker_learning_jobs/{cid}` | Firestore ledger | assignment transactions | Python learning coordinator | bounded map, leased |
| `users/{uid}/voice_object_intents/{id}` | Firestore (new, Go Slice 2) | Go S5, S6 | Python sweeper | closed on completion |
| Redis `users:{uid}:speech_profile_duration` | cache (`redis_db.py:1429-1440`) | S5 | S4 | none |
| Redis `urls:{path}` | cache | S3, S4, S7 | same | 3599 s |
| Redis `speaker_tag_clip_v2:<sha256>` | verdict cache (hashed key) | S10, S14 | same | 12 h valid / 5 min error |
| in-process embedding cache | memory | embedding client | same pod | 1800 s, 2048 entries (`utils/speakers/embedding_cache.py:16-17`) |
| STT circuit state | memory, per pod | the streaming client | S2 | process lifetime |

### Crash, race and partial-failure table (Go rules)

| Point | Durable | Finisher | Required result |
| --- | --- | --- | --- |
| Marker lands while a Go Slice 1 write is in flight | nothing | — | `Fenced` aborts → `ErrOwnerDeleting` → gate response (`account-lifecycle` G2.1) |
| S19 retried by the client | person | — | the retry finds the value unchanged and writes nothing; no second generation bump |
| S11 races S10's claim on one conversation | claim committed | — | `shown` requires the issued binding (`owner_confirmation.py:32-48`); a mismatch is skipped, not an error |
| S12 twice concurrently | streak | — | the transaction retries; the streak counts both |
| S5 crash after the embedding commit, before the GCS write | embedding + open `upload` intent | sweeper | the old object stays and the intent expires as abandoned; `has_profile` is unchanged (B6) |
| S5 crash after the GCS write, before the intent closes | object + open intent | sweeper | the sweeper checks the marker, then closes the intent or deletes the object by generation (B1.4) |
| S5 upload in flight when deletion starts | intent + maybe object | writer (B1.4), else sweeper, else wipe step 10 | no voice object survives a `completed` marker |
| Two S5 uploads for one owner | two intents | — | last embedding commit wins; the object write uses the generation precondition read at intent time, so the losing writer's object never overwrites the winner's |
| S6 or S8 crash after the reference change commits | delete intents | sweeper | objects deleted; `NotFound` = done |
| Teaching publish races S6, S8 or S13 | label + ledger | learning job | the job's `expected_updated_at` / receipt-generation fence refuses the stale publish (`database/users.py:1352-1353`) |
| S18 opt-out races a learning job | consent + version | — | publication re-reads consent and version in its transaction and refuses |
| Legal hold placed during a delete intent | intent | executor | the executor's gate acquisition refuses; the intent waits for release |
| Account restored (`cancelled`) with open intents | intents | sweeper | intents resume under their own fences |

## 6. Departures and placement

| Item | Wave 4 | Why |
| --- | --- | --- |
| S1, S3, S4, S7, S11, S12, S15, S17, S19 | Go candidates (Slice 1) | read or metadata only; parity cases in §7 |
| S2 STT availability | **Python** | Python answers from the serving pod's own STT circuit. A Go answer would need a shared circuit signal; that is a separate design |
| S5, S6, S8, S9, S10, S13, S14, S16, S18 | **Python** until §4 holds | biometric writes, ML calls and speaker-authority writers |
| `cmd/pushd` `speakerLearner` | shadow | S2-G2 |

**Departures: none.** Slice 1 reproduces every status code, body and header, and makes the same GCS, IAM and Redis
calls per request.

## 7. Verification

No slice is authorized until these pass on the Firestore emulator and fakes for GCS, Redis, IAM signing and the hosted
services. "Both" means the Python and Go runtimes answer identically.

**Slice 1, both runtimes:**

1. `sp-status-<state>` for each of: no bucket; no profile; profile without a duration key; profile with a duration
   key; duration key without a profile; 0, 1 and 3 additional recordings. Checks the S1 and S4 bodies (B6).
2. `sp-v4-url` and `sp-expand-list[-person]`: the URL shape, `null` / `[]` for a missing bucket, and a cache hit that
   serves the cached URL.
3. `sp-ignored-voices`: 0, 1 and 60 markers; a deleted, a discarded, a recording and a failed conversation are each
   skipped; the cap is 50; the order is newest first.
4. `sp-settings-get`: absent root document, absent fields, and explicit `false` values.
5. `sp-shown-dismiss`: the first-time flag, `set_shown=false`, a matching and a mismatched owner binding, and the
   dismiss streak.
6. `sp-pin`: pin, unpin, unchanged value (no write, no generation bump), unknown person `404`, a client retry of the
   same pin (no second bump), and no `port_mutations` document written.
7. `sp-fenced-<route>` for S11, S12, S19: the marker lands between the transaction's read and its commit → no write,
   and the gate response.

**Custody, emulator (before the named writer merges):**

8. `sp-wipe-<store>` for each store in §3 B5: seed the store, run the Python wipe to `completed`, and find no document,
   field, key or object for the uid.
9. `sp-upload-vs-wipe`: start S5. Land the marker after the intent commit, and again after the GCS write → in both
   orders, no object survives a `completed` wipe, and the client gets the gate response.
10. `sp-delete-crash-<point>`: kill after the reference commit and again after each object delete → the sweeper
    completes, and no reference points to a missing object.
11. `sp-consent-optout-race`: a learning job publishes while S18 opts out → exactly one of these holds: the job
    published before the opt-out and the opt-out cleared the pool, or the publish refused.
12. `sp-legal-hold-delete`: a hold is placed with a delete intent open → the object survives until release.

## Requests

| File | To | Blocks |
| --- | --- | --- |
| [`requests/slice-1-registration.md`](requests/slice-1-registration.md) | `gp-00-captain` | Slice 1 mounts |
| [`requests/speaker-learning-sweeper.md`](requests/speaker-learning-sweeper.md) | coordinating thread (Python speaker-learning owner) | S2-G2 |
| [`requests/speaker-authority-twins.md`](requests/speaker-authority-twins.md) | coordinating thread (speaker auto-enroll and person-pool owner); `user-content` lane | S2-G3 |
| [`requests/voice-object-custody.md`](requests/voice-object-custody.md) | coordinating thread (Python wipe owner); `account-lifecycle` | §3 B1, B5; §7 cases 8–10 |
