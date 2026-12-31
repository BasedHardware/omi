# Measure live transcript coverage on uploads with no detected speech

After acceptance, the Python edge samples 5% of ordinary platform-funded Go
vendor pieces with zero speech spans. Failed attempts, cache hits and abandoned
trim passes get no draw. A lost acceptance reply can lose a sample. Separately
accepted retries and overlapping uploads can count time twice. Positive spans
below the sending minimum stay out. This changes no skip, transcription or
audio retention. A busy pool drops the observation without waiting. Only owner,
optional conversation, language group and capture interval go to the worker.
No identifiers or text enter the counters.

Create the Omi rule `batch_zero_span_sample` as inactive to stop new lookups.
The worker checks the shared flag snapshot independently of cloud admission.
An absent or cold rule defaults to sampling. Failed refresh keeps the last
known rule and started reads can finish. Flag refreshes are separate from
the lookup budget. A shared Redis key grants 8,000 slots per UTC day, with
no refunds or retries. Resetting, evicting or splitting the key breaks the cap.
Without Redis the worker skips the lookup.

Each read-only snapshot checks the owner, account deletion, legal hold, up
to two conversation queries and a tombstone. At most six document reads per
slot allow 48,000 per day. Named uploads read only the target. Otherwise
prefer the latest recording starting before the piece ends, ahead of derived
v3 cards. If none exists or it finished at or before the start of the piece,
check the latest conversation starting before the piece ends. Both queries
use existing indexes. Earlier overlaps may be missed. No part or archive reads.

Account restrictions, deletion requests and legal holds count as `excluded_account`.
Blocked, shared, quarantined, migrating, merging or tombstoned conversations
count as `excluded_row_state`. The live writer stores the session sync setting.
An absent or invalid setting counts as `excluded_consent_missing` and an explicit
false value counts as `excluded_consent_off`.

The worker verifies encrypted speaker records against the owner and segment ID
to recover the original scope. An unreadable transcript or speaker record makes
the piece `unavailable`. So does an overlapping, non-deleted line with words
whose scope remains ambiguous or conversation-only, including when storage
drops speaker records. An overlapping live line with malformed capture bounds
also makes the piece `unavailable`. Untargeted samples do not compare devices.
A `miss`
includes no conversation, a non-live target or no overlapping live words.

Sum daily increases by primary language group. In a complete 5% sample,
multiply the sum of `covered` and `gap` in `omi_batch_pipeline_zero_span_sample_total`
by 20 to estimate matching pieces. Any positive overlap with a live word
qualifies. A gap requires at least one second uncovered in total. Other matches
count as covered. For `omi_batch_pipeline_zero_span_sample_seconds_total`,
multiply by 20 and divide by 60 for minutes. The `matched` kind measures entire
matching pieces. The `uncovered` kind subtracts the union of live line intervals
clipped to each piece, even for subsecond gaps. Lines can span pauses and
gaps can contain silence. Neither measure establishes missed speech, accuracy,
unique people or recoverable words. Check quota, unavailable, disabled, busy,
invalid and excluded outcomes before extrapolating. Missing samples can bias totals.
