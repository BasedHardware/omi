# People in the refused-upload sample

The [existing worker](2026-12-24-refused-speech.md) records membership after a bundle wins
the existing deduplication and daily budget checks, before decoding or comparing any file.
All refusal reasons that reach this worker contribute to one expiring Redis set.
The member is the full account digest. Phone changes, regrouped files and multiple reasons
cannot create another entry for the same account.

`refused_speech_sample_totals` is a snapshot. Read the latest line once, without adding
snapshots or the separate per-phone statistics. It reports `unknown_accounts` and leaves
`proven_missing_accounts` null because the worker cannot prove loss of every copy.
It never reports an account as complete. Manifest times establish neither ownership
nor matching bytes nor durable storage. Existing speech seconds, including uncertain
clock edges, describe the sampled uploads only. The same file in another bundle can
contribute seconds again. Those seconds never decide the status of an account.

The count covers distinct accounts whose sample membership was successfully recorded.
Busy workers, unusable clocks, sampling, deduplication, the daily cap and failed writes
can exclude accounts. A failed later measurement cannot clear an existing member.
The sample must not be multiplied up to the whole population. Selection depends on both
the reason and how many times an account has uploaded.

The new set starts empty, separately from the per-phone duration sums. Redis returns
only its cardinality to the reporter. The minimum is ten accounts and the report interval
is at least ten minutes. The set expires on January 9, 2027 at 00:00 UTC. No raw IDs,
file names, hashes or speech appear in this report. No additional recording, Firestore
or object reads are needed. The existing measurement switch also stops new admissions.
