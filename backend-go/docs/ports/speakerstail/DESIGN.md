# Speakers tail and Pendant Journal

## Scope and route audit

Dark unit on `e3483f333da3`. Only the test harness builds the unit. Nothing in
`cmd/apid` imports it. All paths below are relative to `backend/` for Python.
The audit counts HTTP decorators plus factory registrations, using the method and
unmodified path as a pair. `routers/pendant_journal.py:68-73` delegates to
`utils/batch_pipeline/pendant_journal_routes.py:22-80`.

| Method | Path | Python source | Success |
| --- | --- | --- | --- |
| POST | `/v1/conversations/{conversation_id}/speakers/{speaker_id}/reject` | routers/speaker_labels.py:45-123 | 200 conversation |
| GET | `/v1/users/people/{person_id}/voice-matches` | routers/speaker_labels.py:126-145 | 200 matches |
| GET | `/v1/speaker-tag-prompts` | routers/speaker_tag_prompts.py:45-51 | 200 prompt set |
| POST | `/v1/speaker-tag-prompts/answer` | routers/speaker_tag_prompts.py:69-96 | 200 answer outcome |
| GET | `/v1/speaker-tag-prompts/clip` | routers/speaker_tag_prompts.py:99-145 | 200 base64 WAV |
| DELETE | `/v1/speaker-tag-prompts/ignored-voices/{conversation_id}/{speaker_id}` | routers/speaker_tag_prompts.py:156-165 | 204 empty |
| PATCH | `/v1/users/voice-profile-settings` | routers/speaker_tag_prompts.py:173-176 | 200 settings |
| GET | `/v1/conversations/{conversation_id}/recording-speakers` | routers/recording_speakers.py:37-54 | 200 transcript |
| PATCH | `/v1/conversations/{conversation_id}/recording-speakers` | routers/recording_speakers.py:20-34,57-71 | 200 per-member counts |
| GET | `/v1/pendant-journal/capabilities` | routers/pendant_journal.py:83-93 | 200 capability |
| POST | `/v1/pendant-journal/epochs` | routers/pendant_journal.py:76-88,96-98 | 200 source binding |
| POST | `/v1/pendant-journal` | utils/batch_pipeline/pendant_journal_routes.py:27-53,78 and routers/pendant_journal.py:37-62 | 200 receipt |

### Deduplication

Read `git show origin/lane/cloud-w6-bundle-wave4-dark-units:backend-go/internal/api/speakers/unit.go`
at `0773f3d3c35f`. The earlier unit owns six pairs. Five occur in the 17 HTTP
pairs above and below. Its sixth, `GET /v3/speech-profile/status`, is outside
these routers. The set difference contains exactly 12 pairs. The intersection
of the two Go units is empty. `TestDarkManifest` checks all six exclusions.

| Wave 6 pair omitted here | Python source |
| --- | --- |
| `POST /v1/speaker-tag-prompts/shown` | routers/speaker_tag_prompts.py:54-59 |
| `POST /v1/speaker-tag-prompts/dismiss` | routers/speaker_tag_prompts.py:62-66 |
| `GET /v1/speaker-tag-prompts/ignored-voices` | routers/speaker_tag_prompts.py:148-153 |
| `GET /v1/users/voice-profile-settings` | routers/speaker_tag_prompts.py:168-170 |
| `PATCH /v1/users/people/{person_id}/pinned` | routers/people.py:12-21 |

### Socket contract only

`utils/batch_pipeline/pendant_journal_routes.py:55-79` defines the excluded
`/v1/pendant-journal/stream` upgrade. Authenticate the listen principal separately.
Require `SocketProtocol` (omi.pendant.journal.v1) or close 1002. Wait at most
`SocketIdle` (90 seconds) per receive or close 1001. Accept binary messages up to
`MaxEnvelope` (1,430,869 bytes), otherwise close 1009. Each frame uses
`ParseEnvelope(data, Socket)`, shared quota and fresh authority. An `Envelope`
carries a `Source`, generation, transport and either an exclusive End or ordered
`Leaf` values. Send JSON `Receipt` or `JournalStatus`. Disconnect has no terminal
effect. No upgrade handler is registered.

## Implicit state

The shell supplies Firebase/admin UID authentication and the deletion gate. Every
adapter request uses the live `apix.Call`. Firestore reads and writes include
the account marker in the same snapshot. Time comes from the injected clock.
The three prompt limits are 20/60/60 requests per hour for list/answer/clip
and fail open. The journal uses one custom, fail-closed Redis counter of 240
per minute for all operations so upload can return its own retry envelope
(routers/pendant_journal.py:37-57 and database/redis_db.py:1209-1230).
Only a tenant hash enters the derived prompt cache key. Cached hints never
authorize a read. Gate contention uses Retry-After 2 and status 503 for an
answer, 409 for rejection (utils/other/account_gate_http.py:9-15).

## Side-effect ledger

| Operation | Reads, writes and port boundaries |
| --- | --- |
| Reject and answer | Resolve the owner conversation, person and prompt state. Commit generation, identities and marker changes with the assignment effects. The Effects port stages evidence retraction and learning in the transaction. The Audio port schedules deletion of retired profiles after commit. See utils/manual_speaker_assignments.py:283-394, database/speaker_assignment_effects.py:72-99 and utils/speaker_tag_prompts/service.py:644-935. |
| Matches and list | Check person ownership, bound matches to five and three seconds. Read settings and pacing, then at most 30 recent conversations over 48 hours. Evidence owns entitlement, embeddings, ranking and claims. Empty results remember the check. See utils/speaker_voice_matches.py:1-28, utils/speaker_tag_prompts/service.py:94-120,346-503. |
| Clip | Read owner, deletion, lock and revision before Audio signs or reads. Audio verifies coverage, single-speaker text and owner binding. Record the played PCM SHA-256 before replying with mono 16 kHz PCM16 WAV. See utils/speaker_tag_prompts/coverage.py:27-46 and utils/speaker_tag_prompts/service.py:123-233. |
| Restore | Remove the marker by identity and all three hashed answers, dropping only covered negative decisions. See database/voice_profiles.py:349-459 and utils/speaker_tag_prompts/selection.py:71-73. |
| Settings | Merge provided fields, advance privacy version and atomically retract indexed pools on opt-out. Bump People generation and delegate recurring profile retraction. Source is never persisted. See database/voice_profiles.py:38-61 and database/speaker_auto_enroll.py:208-276. |
| Recording | Query owner-local scope membership. Project ordered lines with offsets. Validate all selections, then recheck each member before writing. Cap at 64 members, 10,000 segments and 30 scopes. See config/recording_speakers.py:5-25 and utils/recording_speakers.py:49-108,118-297. |
| Speaker mutations | Best-effort Redis deletion of the owner's derived prompt hint after commit. Redis errors cannot reverse a committed label. |
| Discovery and enrollment | Check cohort, funding, recording consent and privacy generation. Registration qualifies storage and creates the source epoch with a rolling eight-per-minute budget. Release is always false. See utils/batch_pipeline/pendant_journal_service.py:21-44,64-117. |
| Offer, Put and End | Verify strict keys and manifest, enforce epoch bounds and classify coverage. Reserve an immutable locator before calling Archive. Archive verifies Opus and conditionally stores encrypted bytes. Commit page, frontier, obligation, dispatch and generation evidence together. End only sets an exclusive ordinal. See utils/batch_pipeline/pendant_journal_transport.py:44-137, database/pendant_journal_reservations.py:38-95 and database/pendant_journal_intake.py:107-205. |

## Crash and race table

| Interruption or concurrent change | Outcome |
| --- | --- |
| Deletion starts before a transaction commits | Firestore retries against the marker or refuses the request. |
| Label transaction fails | No receipt, marker, learning or deletion escapes. A crash after commit can leave blob cleanup or cache eviction outstanding. |
| Restore meets a newer assignment | Generation and rejection kind preserve later or positive decisions. |
| Recording changes between discovery and save | Revalidate the expected voice for each segment. Report partial results for members already committed. |
| Two registrations for one epoch | Retry observes the same binding without spending a second slot. |
| Crash after reservation or object create | The intent retains the physical locator. Retry uses the same conditional create and verifies existing bytes. |
| Authority changes during archive I/O | The second transaction refuses acknowledgement. The phone retains its original. |
| Dispatch wake lost | Work and dispatch records commit with coverage. Replay reads stored ranges without duplicate work. |

## Dark boundaries and deviations

There is no production composition, external SDK call, analytics emitter or
in-process wake here. Tests supply local Audio, Effects, Evidence and Archive
ports. A live mount would need those implementations, including destructive
operation fencing, owner-evidence validation, authorization and learning.
The adapter handles plain inline transcripts and receipts. Protected and
compressed assignment writes require a codec before cutover. Conversation
projection is limited to the fields handled here. Recording discovery uses
the scope index and legacy origin/session fields. Redirects and expansion to
additional scopes from a selected sibling still require parity work. The shell owns body buffering and deadlines, so an early shell
413 or timeout can have a different body from the factory response. Validation
uses bounded FastAPI-style errors rather than echoing private inputs. Journal
reservation recovery for abandoned slots requires an external reconciler.
No client may interpret an HTTP success or a stored leaf as permission to release.
