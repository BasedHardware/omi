# Request: speaker-authority writers — Go twins or Python callees

To: the coordinating thread (owner of `backend/database/speaker_auto_enroll.py`,
`backend/utils/speakers/person_pool.py`, `backend/database/voice_profiles.py` and
`backend/database/speaker_profile_authority.py`), and the `user-content` lane, whose Slice B person and speech-sample
DELETE routes need the same writers. From: `gp-44-speech-speakers`. Blocks: gate S2-G3: `DELETE
/v3/speech-profile/expand`, the speaker `reject` route, `GET /v1/users/people/{person_id}/voice-matches`, tag-prompt
`answer`, ignored-voice restore, and `PATCH /v1/users/voice-profile-settings`.

## What

These writers and checks decide who may hold a voiceprint, and they keep the auto-enroll pools, the recurring-voice
index and the people generation in step:

| Writer | Python | Used by |
| --- | --- | --- |
| `revoke_person` | `database/speaker_auto_enroll.py:352-387` | person delete (`user-content`) |
| `update_privacy` | `:208-283` | voice-profile-settings PATCH |
| `retract_conversation` | `:286-349` | conversation delete (`conversations-write`) |
| `retract_profile`, `remove_sample`, `pool_profile` | `utils/speakers/person_pool.py:134,157,75` | sample delete, learning publish |
| `_invalidate_speech_profile_transaction` | `database/users.py:1407-1426` | sample delete |
| `owner_teaching_authorized`, `person_teaching_authorized` | `database/speaker_profile_authority.py` | every teaching publish |
| `usable_person_voiceprint` | `utils/stt/voiceprints.py` | voice matches, live matching |

## Ask, one of

1. **Python callees (recommended for Wave 4).** An internal OIDC endpoint per writer, which the Go route calls
   **inside** its request. The Go route calls it only after its own fenced read and before answering. The Python side
   keeps its transaction, so each writer stays single-sourced.
2. **Go twins.** Each Go twin reads and writes exactly the same fields in one `docstore.Fenced` transaction, with the
   `people_meta/generation` bump. A cross-runtime emulator test runs the Python writer and the Go twin on the same seed
   and compares `firestore_after` byte for byte, including the privacy-version increment and the
   `speaker_auto_enroll_people` index.

Either way:

- The field contract for the root speaker fields and the people voice fields (DESIGN §5, Implicit state) is frozen in
  one place that both runtimes cite.
- A change to it ships in both runtimes at the same time.

## Why

A Go writer that misses one of these fields makes a voiceprint usable without consent or after revocation. The cost
asymmetry favors callees: they are one HTTP hop on a low-volume settings path, against a duplicated authority layer.
