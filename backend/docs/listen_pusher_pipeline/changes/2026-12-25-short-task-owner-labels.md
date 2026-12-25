# Short cards keep the owner's tasks when the model answers with a voice label

`short_tasks` shows the model display labels, "You" for the account owner's recognised voice and "Speaker A", "Speaker B"
for unnamed ones. The ownership filter (`config/action_item_extraction_policy.py`) compared those labels with the profile
name, so it dropped a task the model had correctly given to "You" as another person's.

- "You" counts as the account owner only when a voice in the transcript carries that label.
- "Speaker A" counts only when it is the only voice in the transcript (Omi's own voice aside) and no segment is bound
  to a person. Naming from speech can bind a person without marking the voice `not_user`.
- `short_tasks` clears a label that counts, because it is not a name. The shared filter itself does not change.
- With a second voice, a letter label stays someone else and the task is dropped as before.

The prompt, the model call and the full notes paths do not change. There is no flag. The existing
`reason=other_owner` drop counter should fall.
