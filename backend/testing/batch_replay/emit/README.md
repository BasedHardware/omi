# Python decision emitter

- The tap retains reads and buffered writes from the last transaction attempt.
  It publishes only after the store returns successfully.
  `test_retry_publishes_only_successful_attempt` and
  `test_failed_transaction_publishes_nothing` cover both paths.
- Direct writers use the replay-scoped mirror callback after commit.
  `test_refresh_hooks_are_scoped_and_deduplicated` covers repeated observations
  and hook restoration.
- The extractor classifies known row transitions and surfaces unattributed
  writes by table. See `test_extracts_boundary` and
  `test_unknown_write_has_no_attribution`.
- The wire writer uses canonical JSON and ties-to-even millisecond strings.
  See `test_jcs_and_decimal_seconds`.
