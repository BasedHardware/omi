# Display reconnects

Listen coordinates display sessions through Redis so a phone can reconnect on a
different replica. The replacement waits for the old provider to close. Up to
three installs can run at once. The existing experiment gate and audio format
are unchanged. Coordination failures affect only the optional display stream.

See `tests/unit/test_reliability_experiment_live_words.py` for local and
cross-replica handoff, cleanup, and concurrent device coverage.
