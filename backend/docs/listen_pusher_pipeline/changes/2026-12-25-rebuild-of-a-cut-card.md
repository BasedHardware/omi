# Nothing is rebuilt from a card with a deleted piece

An owner can delete a piece of a recording that also lies inside a neighbouring conversation card. A detail read shows
that card without the piece ([card visibility](../audio-custody-and-playback.md)). Reprocess, the retries and the
summary builder now follow the same rule.

- `POST /v1/conversations/{id}/reprocess` on such a card answers 200 with the card as a detail read shows it and runs
  nothing. A discarded card is restored first, which needs no model. The phone's conversation page
  counts an answer without a summary as a failed attempt.
- A card of which a detail read shows nothing answers 404 here too. A deletion state that cannot be read answers the
  typed retryable 503. The rate-limit slot goes back whenever nothing ran: the 200, the 404, the 503 and a restore that
  failed.
- The attention Retry, retry-all, the automatic retry and the summary builder (`v3/service._process`) run on such a card
  only when its transcript was rebuilt after the deletion. The automatic retry decides this before it spends its daily
  budget. The builder settles the row as skipped, unless other text landed meanwhile. That text stays due.
- All of them check again right before the save (`before_persist`). A piece deleted while the model works stops the save
  and every task, memory and webhook behind it. Reprocess then answers the same 503. When the delete is complete by
  then, the card is not marked failed.
- The builder and the automatic retry leave the card due while the state cannot be read. They also wait while a delete
  is releasing its claims: for up to 10 minutes after the marker, a line that lies in two cards seems to be in the
  deleted piece. A backfilled card waits in the same way: it keeps its owed notes, uses no attempt, and its next step
  comes 10 minutes later.
- The app prompt test reads only the remaining lines.

A deleted piece also counts when it overlaps a line that runs past the end of the card. Deletion data that was read but
cannot be parsed, such as a span without length, counts as a deleted piece. A card that is shown reduced only because
its recording claims it from a moment after its start has nothing deleted and is processed as before.

A card with a deleted piece carries `updated_at`: the latest Firestore update time among the card row, the recordings it
stands on (after following merges) and the existing deletion markers of other cards on those recordings. A client can
tell from it that its cached copy is out of date, and a plain read does not move it. The Mac replaces its whole copy
when an answer has a revision, so the view also carries `starred` and `folder_id`. Other reduced views have no
`updated_at`.

No flag or data rewrite. See `tests/unit/test_cut_card_rebuild.py` and `tests/unit/test_recording_retry.py`.
