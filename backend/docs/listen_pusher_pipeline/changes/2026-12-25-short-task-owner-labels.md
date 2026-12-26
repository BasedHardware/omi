# Short cards keep the owner's tasks when the model answers "You"

`short_tasks` shows the model display labels: "You" for the account owner's lines and "Speaker A", "Speaker B" for
unnamed voices. The ownership filter (`config/action_item_extraction_policy.py`) compared "You" with the profile name,
so it dropped a task the model had correctly given to the owner as another person's.

- "You" counts as the account owner when at least one line of the transcript carries that label. The check is per line,
  because one voice can have both owner and unlabelled lines.
- `short_tasks` then clears the label, because it is not a name, and sets `capture_owner` to `user`.
- "Speaker A" is never taken as the owner, also when it is the only voice. The shared filter does not change.

The prompt, the model call and the full notes paths do not change. There is no flag. The existing
`reason=other_owner` drop counter should fall.
