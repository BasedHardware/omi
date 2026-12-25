# Speech and speakers, Slice 1

The six declarations in `internal/api/speakers` are unmounted. The Python routers
remain authoritative. All six require a Firebase user or an admin key with a UID,
and enforce the account deletion gate. Only shown accepts a body (64 KiB).
The unit mixes reads and mutations, so it cannot be mounted as a read-only unit.

| Route | Effect | Python owner and contract |
| --- | --- | --- |
| GET /v3/speech-profile/status | ReadWithCache | speech_profile.py checks existence, gates duration, counts signed samples and checks existence again for the URL |
| POST /v1/speaker-tag-prompts/shown | Mutation | speaker_tag_prompts.py records optional set pacing and stamps matching issued cards in 30 recent conversations over 48 hours |
| POST /v1/speaker-tag-prompts/dismiss | Mutation | speaker_tag_prompts.py advances the dismissal streak and returns 204 |
| GET /v1/speaker-tag-prompts/ignored-voices | PureRead | speaker_tag_prompts.py returns the newest 50 visible voices from up to 200 stored markers |
| GET /v1/users/voice-profile-settings | PureRead | speaker_tag_prompts.py defaults absent or null preferences to true |
| PATCH /v1/users/people/{person_id}/pinned | Mutation | people.py returns the public Person or 404 and changes revision and People generation only on a transition |

## Implicit state

Firestore reads use tenant-relative paths in ReadTenant. The ignored list reads
each distinct referenced conversation in the same snapshot. Python batches
these lookups. Measure the sequential reads against the request deadline before
cutover. The visibility switch follows HOME_HIDE_BELOW_FLOOR_ROWS.
All metadata writes use Fenced transactions under the authenticated owner.

Status uses only object existence, prefix listing and IAM signing of GET URLs.
An unset bucket yields an empty status. Python persists
`users:{uid}:speech_profile_duration` without expiry. Status only reads it,
returning zero on absence or read failure. A signed URL lasts 3600 seconds
and its derived `urls:{path}` cache entry lasts 3599 seconds.

## Crash and race table

| Interruption | Durable outcome |
| --- | --- |
| Deletion begins after admission | Each Firestore transaction checks the marker again and refuses a blocked owner |
| Profile disappears between checks | The URL can be null even when the first check succeeded. Earlier URL cache fills can survive a later failure |
| Shown stops after pacing | Pacing and prior card stamps persist. A retry can count another set. Replaced or already shown cards are skipped |
| Shown stops before telemetry | The best-effort event can be lost. Only set_shown=true emits after all writes |
| Two dismissals overlap | Transaction retries preserve both increments. A client retry is another dismissal |
| Pin response is lost | Pin, revision and generation commit together. Repeating the same value writes nothing |

The 29 cases under `internal/api/speakers/testdata/slice-1` are draft inputs.
Their tests check coverage and structure. Python recording and replay with GCS,
IAM and Redis fault fixtures remain cutover work.
