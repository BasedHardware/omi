# New notes keep what a person did to their tasks

Writing notes again listed a conversation's tasks, deleted them all and created the new extraction in a second commit. A
finished, edited, typed or cancelled task was lost, a deleted one came back, two workers doubled the list, and a stop between
the commits lost it. A second finalization job added every task again.

All of these paths now share one transaction that replaces only tasks nobody touched and keeps a receipt of the rest. See
[the contract](../conversation-lifecycle.md). No flag, no migration: tasks and conversations written before this change are
judged by the same Firestore timestamps, and get their receipt at the next rewrite. Until then, a hard-deleted task of
theirs cannot be recognised.

Proof: `tests/integration/test_task_rewrite_emulator.py`.
