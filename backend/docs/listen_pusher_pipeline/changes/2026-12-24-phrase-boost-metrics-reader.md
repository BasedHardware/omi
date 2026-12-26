# Batch qualification metrics

Each pump now exposes `omi_batch_worker_loop_age_seconds` at scrape time.
The pod supervisor preserves the process index on the gauge. A fresh response
can omit a child, so the [qualification reader](../../runbooks/phrase-boost-canary.md)
requires both pump clocks and the existing per-child gate counters. The controller
distinguishes restarts inside a pod by container ID and restart count.

The reader has no live identity or routing adapter. No canary, rollout, admission,
autoscaler or controller command is enabled by this change. Offline evidence is
in `backend/tests/unit/test_phrase_boost_reader.py`.
