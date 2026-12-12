# gp-transcribe-http

The dark unit lives in `internal/api/transcribehttp`. No binary mounts it. All citations refer to `db62e623563416e09f8a24ce0e7609cbd394c832`.

## HTTP surface

All routes use the authenticated owner, the deletion gate, default timeout, first-party user profile domain and no route-specific rate limit. The shell accepts Firebase and admin UID credentials and validates supplied BYOK headers. See `backend/utils/other/endpoints.py:312-335` and `backend/route_policy_manifest.yaml:1092-1139`. Successful responses are HTTP 200. The response models are in `backend/routers/speech_profile.py:36-60`.

| Method | Path | apix effect | Success | Source |
| --- | --- | --- | --- | --- |
| GET | /v3/speech-profile | EffectPureRead | has_profile boolean | backend/routers/speech_profile.py:63-65 |
| GET | /v3/speech-profile/stt-availability | EffectPureRead | available boolean | backend/routers/speech_profile.py:68-75 |
| GET | /v4/speech-profile | EffectReadWithCache | url string or null | backend/routers/speech_profile.py:78-80 |
| GET | /v3/speech-profile/status | EffectReadWithCache | has_profile, duration_seconds, sample_count, url | backend/routers/speech_profile.py:83-100 |
| POST | /v3/upload-audio | EffectMutation | url string | backend/routers/speech_profile.py:111-174 |
| DELETE | /v3/speech-profile/expand | EffectMutation | {"status":"ok"} | backend/routers/speech_profile.py:182-200 |
| GET | /v3/speech-profile/expand | EffectReadWithCache | array of signed URL strings | backend/routers/speech_profile.py:203-207 |

`backend/routers/transcribe.py:198,261,273` declares only WebSockets at /v4/listen, /v4/live-words and /v4/web/listen. Those stay with listend. This revision has no transcribe_v2.py, primary-profile DELETE, separate person upload or HTTP transcription operation in these routers.

## Boundaries

ProfileStorage owns literal object names, object existence and ordered listing, one-hour GET signing, gated upload and idempotent delete. An unconfigured bucket yields absent reads, empty listings and no-op deletes. Upload requires a bucket and must enforce the storage owner gate. The returned upload URL is public, while GET uses a signed URL. See `backend/utils/other/storage.py:158-166,334-389,391-415,424-431,480-494,2371-2388,2409-2437`.

AudioAnalyzer owns WAV decoding, VAD and transcoding, the processed header duration and embedding extraction. Availability reads the primary circuit without starting a stream. See `backend/utils/stt/streaming.py:335-342`, `backend/utils/stt/vad.py:300` and `backend/utils/stt/speaker_embedding.py:97`. Tests substitute both ports.

At this base archcheck treats internal/store as a family. The store uses a generic reference and a three-method transaction interface. The API depends only on Records. Future binary wiring should bind a fresh Store[docstore.Ref] in Ports.Records for each call using call.Tenant(), the injected clock, docstore.Doc and these request-local operations.

- Fenced calls db.Fenced(ctx, call, call.Tenant(), callback) and passes its *docstore.Tx to the store callback. Never retain the call after return.
- Get binds redisx.Client.Get to ctx. Command binds redisx.Client.Do to ctx, absorbing connection and memory pressure errors as in `backend/database/redis_db.py:455-483`.
- The test bench supplies real emulator transactions with document reads, staged updates and generation increments, plus a private Redis server. It exercises store callbacks through the mounted test shell. It does not exercise a production docstore.Fenced binding, real auth providers, the learning job reconciler or vendor clients.

## Implicit state

- Presence always checks `{uid}/speech_profile.wav` with no age limit or Redis presence key. Status checks existence again for the URL, gates duration on the first check and signs the additional recordings even when only counting them. An absent URL is null. An empty list is []. See `backend/routers/speech_profile.py:91-100` and `backend/utils/other/storage.py:363-389,402-415`.
- `users:{uid}:speech_profile_duration` has no expiry. Reads fail open to zero. The stored duration is the processed duration plus five seconds, or zero for a missing duration. Signed URLs use `urls:{blob.name}` with 3599 seconds TTL, including the bucket prefix only for a bucket shared with derived audio. Neither upload nor sample deletion evicts those keys. See `backend/database/redis_db.py:508-529,1427-1440` and `backend/utils/other/storage.py:2424-2437`.
- A missing multipart file produces 422. WAV decode failure, wrong rate, duration outside the inclusive 5–180 second range and empty VAD output produce distinct 400 details. The codec error mentions opus despite the WAV input. The client filename never becomes a local path. The 50 MiB per-part limit returns 400. The apix body bound adds 64 KiB of multipart overhead. This extra whole-body bound can reject oversized multipart envelopes before decoding. Python applies only the per-part cap here. See `backend/utils/multipart.py:20-31,107-126,159-166,185-201` and `backend/routers/speech_profile.py:111-150`.
- GET treats literal person_id=null as a person. DELETE maps it to the owner. Missing memory_id or missing/invalid segment_idx produces 422. The last scalar wins. The object is `{memory_id}_segment_{segment_idx}.wav` under `{uid}/additional_profile_recordings/` or `{uid}/people_profiles/{person_id}/`. See `backend/routers/speech_profile.py:182-207`.
- Missing or dismissed people provide no teaching IDs. Read the stored provenance only. The Python learning projection can separately reconcile jobs, which stays outside this unit. See `backend/database/users.py:1301-1318`, `backend/database/speaker_learning_jobs.py:975-1014` and `backend/utils/speech_profile_deletion.py:4-27`.
- Legacy retraction clears speech_samples and speech_sample_transcripts to empty arrays and speaker_embedding and speech_sample_source to null. Pooled profiles retract matching person_voice_confirmations and person_voice_base, rebuild version 3 samples and normalize the centroid. The generation increment at users/{uid}/people_meta/generation commits with updated_at. See `backend/database/users.py:1494-1520`, `backend/database/people_generation.py:13-19`, `backend/utils/speakers/person_pool.py:59-72,134-154`, `backend/utils/speakers/refinement.py:13-21`, `backend/utils/owner_voice_evidence.py:11-12` and `backend/utils/stt/speaker_match.py:240-250`.

## Crash and race table

| Interruption or overlap | Durable result |
| --- | --- |
| Decode, VAD or extraction fails | No writes. Extraction failure gives 503. |
| Existing-user update fails | 503. No object replacement. The Firestore update requires users/{uid} to exist. |
| Blob upload fails | speaker_embedding and speaker_embedding_updated_at have committed. The prior duration survives. |
| Cache write fails after upload | Blob and voiceprint remain. Duration can be stale. Concurrent uploads share no temporary path and have no distributed atomic commit. |
| Delete fails before person lookup | No Firestore change. A missing object alone permits retraction. |
| Teaching changes after lookup | Compare captured segment IDs against the transaction snapshot. Preserve replacements with disjoint IDs and advance the generation fence. Only paths from the committed attempt are eligible for cleanup. |
| Cleanup fails after commit | Removed profile references stay removed. Orphaned objects can remain. Ignore foreign-owner paths even in a corrupt document. |

Upload ordering follows `backend/routers/speech_profile.py:152-174` and `backend/database/users.py:1567-1576`. Deletion ordering follows `backend/routers/speech_profile.py:191-200` and `backend/database/users.py:1494-1520`.
