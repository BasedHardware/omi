# Nothing is rebuilt from a card with a deleted piece

An owner can delete a piece of a recording that also lies inside a neighbouring conversation card. A detail read shows
that card without the piece ([card visibility](../audio-custody-and-playback.md)). Reprocess, the retries and the
summary builder now follow the same rule.

- `POST /v1/conversations/{id}/reprocess` on such a card answers 200 with the card as a detail read shows it, runs
  nothing and returns the rate-limit slot. A discarded card is restored first, which needs no model. Clients already
  treat an answer without a summary as "no summary was made".
- A card of which a detail read shows nothing answers 404 here too. Only a deletion state that cannot be read answers
  the typed retryable 503, and that also returns the slot.
- The attention Retry, retry-all, the automatic retry and the summary builder (`v3/service._process`) run on such a card
  only when its transcript was rebuilt after the deletion. The automatic retry decides this before it spends its daily
  budget. The builder settles the row as skipped, and leaves it due when the state cannot be read.
- All of them check again right before the save (`before_persist`). A piece deleted while the model works stops the save
  and every task, memory and webhook behind it. Reprocess then answers the same 503.
- The app prompt test reads only the remaining lines.

A deleted piece also counts when it overlaps a line that runs past the end of the card. A card that is shown reduced only
because its recording claims it from a moment after its start has nothing deleted and is processed as before.

A card with a deleted piece carries `updated_at`: the latest Firestore update time among the card row, the recordings it
stands on (after following merges) and the existing deletion markers of other cards on those recordings. A client can
tell from it that its cached copy is out of date, and a plain read does not move it. The Mac replaces its whole copy when
an answer has a revision, so the view also carries `starred` and `folder_id`. Other reduced views have no `updated_at`.

No flag or data rewrite. See `tests/unit/test_cut_card_rebuild.py` and `tests/unit/test_recording_retry.py`.
