# Count why a captured owner fact loses its subject

Since 2026-10-28 (#23898) most facts the model attributes to the owner are stored with subject `unknown`, even in
conversations with exactly one recognised owner (SCA-10895). The capture log shows the outcome, not the check that
caused it.

`omi_memory_owner_subject_total{reason}` counts each candidate owner fact once at subject resolution. No attribution,
prompt, write or flag changes.

| `reason` | Stored subject | Meaning |
| --- | --- | --- |
| `attributed` | owner | every check passed |
| `third_party` | contact or other voice | a self-reference spoken by someone else |
| `ungrounded_quote` | unknown | no quote, or not exactly one source row; capture drops these earlier, so expect zero |
| `partial_segment_quote` | unknown | the quote is not the whole transcript segment |
| `unlisted_first_person_form` | unknown | starts with "I", but not a listed form ("I like", "I've") |
| `no_first_person_opening` | unknown | any other opening, including every other language |
| `no_speaker_ids`, `no_owner`, `multi_owner` | unknown | the conversation's owner evidence, as `owner_trust` in the capture log |
| `owner_unconfirmed` | unknown | one flagged owner voice, but the quoted row is carried, legacy or contradictory |
| `quote_not_owner_speech` | unknown | one owner voice, but a quoted row is not proven to be theirs |
| `unknown` | unknown | the speaker binding and the owner-speech check disagree; expect zero |

Reasons follow the order of the checks, so only the first failure is named. A wording failure can hide a speaker
failure behind it: a reason's count is an upper bound on what relaxing that check alone would recover. Retries count
again. Nothing is counted while `SPEAKER_ROLE_PROJECTION_ENABLED` is off, because these checks do not run then.
