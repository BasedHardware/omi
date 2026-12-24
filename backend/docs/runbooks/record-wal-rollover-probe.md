# Session refusal coverage experiment

Measure the fraction of session mismatch refusals for which retained packets or continuous, pinned chunk PCM match the entire upload. Do not change the response, release a device copy, create a receipt or dispatch work.

Leave RECORD_WAL_ROLLOVER_SHADOW_PERMILLE unset until approved. backend-sync accepts 1 or 10 per thousand keyed content digests. Repeats of a digest sample together. Start at 1 after QA. Remove the setting on an unexpected write, changed response, elevated latency or elevated read errors. One comparison runs per process, with a two second response wait. In-flight reads may outlive it.

Use omi_record_wal_handoff_rollover_probe_total for request counts. Report exact_packets and exact_pcm over all sampled refusals and over resolved comparisons separately. Report exclusions, timeouts and unknowns. Raw-live requires packet proof. A failed packet comparison there has no PCM fallback because frame-table reads can exceed the budget. For the early-wait cohort join the decision event to existing request metadata, deduplicate the first refusal per recording interval and require a prior 503 within an hour of capture. Matching an interval does not establish that the previous request contained identical bytes. Never log identifiers or audio. Review by 2026-12-31 and remove after readout.
