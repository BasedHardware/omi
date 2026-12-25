# A merge keeps the tasks of its sources

Source cleanup hard-deleted each source's tasks and the merged conversation got freshly extracted ones, so ticks,
edited dates and wording, hand-added tasks and task-app links were lost. The cleanup now moves the rows to the merged
conversation (same ids; reminders and vectors stay), and a failed move stops that source's deletion so the merge
cleanup is retried. Task extraction for a merged conversation adds only tasks its own rows and its sources' rows lack,
unless the user asks to regenerate. No flag or environment change.

Evidence: `tests/unit/test_action_item_identity_reprocess.py`,
`tests/unit/test_merge_source_delete_cancels_task_reminders.py`.
