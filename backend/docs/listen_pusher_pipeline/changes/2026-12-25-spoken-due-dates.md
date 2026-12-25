# Spoken due dates reach the saved task (2026-12-25)

- The notes model names the day in a small vocabulary (`due_at`) and quotes the words (`due_words`).
  `utils/conversations/spoken_due.py` checks the quote and does the calendar work from the recording's local time; its
  docstring lists one rule per phrase. No quote in the transcript, no date. The task is kept either way.
- A day without an hour reminds at 09:00 in the person's own time zone, or 18:00 when 09:00 has passed.
- A day that is over, or a recording that ended more than three days ago, keeps its day in `due` and gets no `due_at`,
  so no client arms a reminder. The check runs again when the task is saved. Existing tasks are not rewritten.
- A task tagged as an explicit reminder is always saved. If the desktop reminder check refuses the claim, the task goes on
  as an ordinary one.
- "Complete" and "update" change the one open task that certainly matches, or nothing (`existing_tasks.py`). They never
  create a task.
- On a re-run, a task held by a to-do app keeps its date, and an automatic re-run moves no date.
- Every task dropped or changed on the way is counted by reason: `omi_action_item_extraction_dropped_total` and
  `omi_action_item_extraction_changed_total` (`config/action_item_counts.py`).
