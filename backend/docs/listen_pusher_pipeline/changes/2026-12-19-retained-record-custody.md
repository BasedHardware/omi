# Retained recordings stay out of automatic processing

[Protected record custody](../batch-pipeline.md#protected-record-custody) checks marker presence before discovery and in the Python claim and fallback transactions.

Pushd can store buffered audio and playback debt until a token transaction observes retention. The affected conversation then stops without clearing or sealing its token. Other conversations can continue. Native publication and the summary outbox check their transaction snapshots. Workerd checks a fenced conversation snapshot before promoting Finish in Postgres. A marker can still arrive between that snapshot and the SQL commit.

[PR #29332](https://github.com/BasedHardware/omi/pull/29332) leaves routing defaults and recovery eligibility unchanged. Keep Record rollout off pending separate compute and rollout review.
