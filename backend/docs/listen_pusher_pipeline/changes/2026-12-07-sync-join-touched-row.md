# Late sync audio joins the processed conversation it touches

Sync intake keeps an already-processed conversation as the parent when late audio connects several of
them, and excludes every other processed row before it replans (see
[Occasion step 2 merge-path audit](../../listen_pusher_pipeline.mdx#occasion-step-2-merge-path-audit)).
The parent was the earliest processed row in the connected set. Audio that touched only a later one was
then more than the recorded-time continue gap away from the parent, every row it did touch was excluded,
and it became a conversation of its own. Pendants that store audio in short files, delivered out of
order, produced a run of short conversations for one talk this way.

`utils/sync/assignment.py` now picks the earliest processed row that the incoming audio's own interval
touches. When it touches none, the earliest processed row in the set is chosen as before. Processed
conversations are still never absorbed, explicit and live targets keep their rules, and a retry anchor
that is already processed still wins. Existing conversations are not rewritten: only audio that lands
after deploy is joined differently. No flag, env var, wire field or index changes.

Audio that joins a processed conversation follows the existing late-content rules: a new quiet window,
then at most one refresh of the notes when the added speech is material.

Tests: `tests/unit/test_sync_cross_job_assignment.py` covers the join, a replay of the same input, the
unchanged choice between two processed neighbours, and the unchanged fallback. No Pipeline Lab scenario
reaches this path.
