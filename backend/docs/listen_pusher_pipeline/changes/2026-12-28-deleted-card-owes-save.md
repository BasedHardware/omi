# A deleted card makes its recording owe a playback save

A save of permanent [playback audio](../audio-custody-and-playback.md#playback-saver-claims) leaves out what the owner
deleted, and looks at that [once more after it recorded its pieces](2026-12-27-saver-last-look.md). A card deleted after
the last save of its recording now makes the Go session owe one more save, which cuts the card's sound out.

- **The debt is in the delete's own commit.** The row that owes the [later erasures](2026-12-23-go-session-audio-purge.md)
  of the card also names the recordings the card was cut from (`cut_recordings`). Its first run, an hour later, names
  them to `workerd`, with every recording merged into them, because a session keeps the conversation it recorded into.
  The field goes once `workerd` has answered. Until then the run fails and is repeated, like any other run of that row.
  In production a missing `GO_BATCH_WORKERD_URL` is such a failure too. `backend-sync` runs these rows and has it.
- **`workerd` marks the session** (`POST /internal/batch/session-audio-cut`): `audio_retry_at` becomes due now. A session
  that is due earlier keeps its time, so a delete that arrives twice or late postpones nothing.
- **Only a session that can have stored audio is marked**, by the same rule that lists its saved pieces to a save. No
  recording is saved for the first time because of a deletion. Deleted sessions and wiped accounts are never marked.
- **A save that ends keeps a mark that came while it ran.** It clears only its own lease, which ends 15 minutes after the
  claim. A save that ends just as its lease does leaves one more save owed, which finds nothing to do.
- **A recording that is erased whole takes over the rows of its deleted cards**, as before, except for a card that was also
  cut from another recording. That card's row stays, for the other recording.
- **A merge is not a deletion.** The rows that manual merges and their clean-up write name no recording, and neither does a
  card whose time another card has taken over.

A marked session is an owed session like any other: whoever claims those saves it (`pull_listed`: the saver, `on`: Cloud
Run). With the general save switched off it stays owed and nothing is saved. The save of phone audio that was sent again
does not read the mark. `omi_go_batch_session_audio_oldest_owed_seconds` counts from the last publication of a session, so
a card deleted from an old recording shows that recording's age until it is saved.

A recording with an upload that its owner asked to delete is still [never saved again](2026-12-27-saver-last-look.md), so
its mark is cleared without a save.

Roll out `workerd` first: an older one has no such route, and the runs are repeated until it has. Older Python does not
read the field, and its last run of a row removes it with the row. Rolling `workerd` back keeps the marks, which are
ordinary due times.
