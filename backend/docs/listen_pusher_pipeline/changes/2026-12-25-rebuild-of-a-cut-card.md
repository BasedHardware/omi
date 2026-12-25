# Nothing is rebuilt from a card with a deleted piece

A card keeps its stored transcript when its owner deletes a piece of the recording behind it, and every read cuts that
piece out ([card visibility](../audio-custody-and-playback.md)). Reprocess and Create summary read the stored text, so
new notes, tasks and memories could be made from the deleted lines, and the answer carried them.

- `POST /v1/conversations/{id}/reprocess` on such a card now answers 200 with the card as a detail read shows it and
  runs nothing. Clients already treat an answer without a summary as "no summary was made". Notes made from the
  remaining lines would stay hidden like the old ones, because nothing stored proves which text a summary came from.
- The attention Retry, retry-all and the automatic retry skip a card while its stored text still has the deleted lines.
- The app prompt test reads only the remaining lines.
- When the deletion state cannot be read, the answer is the typed retryable 503 and the rate-limit slot is returned.

A card that is shown reduced only because its recording claims it from a moment after its start has nothing deleted and
is processed as before.

A reduced card now carries `updated_at`: the latest Firestore update time among the card row, the recordings it stands on
(after following merges) and the existing deletion markers of other cards on those recordings. Deleting a piece writes the recording and a marker
but not the neighbouring card, so the card's own time would not tell a client that its cached text is out of date. A
plain read does not move it.

No flag or data rewrite. See `tests/unit/test_cut_card_rebuild.py`.
