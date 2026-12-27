# Playback saves near staging expiry

The sampler leader advances due saves whose unheld staging files have at most five days left, 10,000 per pass and the
first to expire first. A save that ended without an answer rests six hours before it moves again. A full claim still
reserves 48 places for recordings published in the last day. What the saver may not claim (the leave-out list, an owner
who refused storage) is not advanced, and nothing is while the list is missing or invalid. The chart keeps saving off by
default.

Use [the saver runbook](../../runbooks/batch-runtime-ramp.md#pull-playback-saves-on-spare-batch-cpu)
to mount the leave-out Secret before enabling `pull_listed`. Workerd checks each claim, page, hand-back and
settlement, in every mode, as long as the file is mounted. The saver's key works only in `pull_listed`: after a switch to
`off` a saver still at work gets 401, and its sessions stay owed.

A save asks workerd before its first upload and before anything is listed for playback. When the person was put on
the list meanwhile, or the conversation was merged into a listed one, it takes back what it wrote and ends as `left_out`.
It asks, and reads the conversation again, also when it found nothing to write, and before it lists or erases anything beside
a deleted card. A save that the owner's settings end asks too, and names the conversation a merge moved the session to. For a
moved session it asks before the first piece.
The same when workerd says it has no valid list just as the sound is to be recorded. After any other failed answer nothing is
erased, because workerd may have recorded it. The session stays owed. Release workerd before the Python services. [Refresh tests](../../../../backend-go/cmd/workerd/session_audio_list_test.go) cover a changed
list between claim and save and a damaged replacement.

`omi_go_session_audio_missing_newest_upload_seconds` is the upload time of the newest staged copy a saver found missing.
Compare it with the time of the last known loss: anything later is a new one.

A recording keeps the lines of a card its owner deleted, and `deleted_spans` says when that card was. A save stores nothing
of that time, to the nearest sample, and the rest of the piece with its pauses. A line that crosses the edge of a deleted card
has no text any more, but the sound on its own side stays. Where the owner also edited lines away, only the lines left are
stored, as before. While a deletion's cut isn't written yet the save waits. When a card is deleted during a save, the save
takes back what `workerd` hasn't recorded and the next one stores what is left.

A save can break off between storing sound and recording it. When a card is deleted later, the next save lists what lies in
the piece's time. An object that lies wholly in the deleted card is erased by its time alone, whichever device it came from and
also when the staged copy is gone. For the others it compares the hashes with the staged sound, so that another device's
piece of the same time stays. One that reaches into the deleted card is replaced: what it holds beside the card is stored
first, then the old object is erased, and only what is missing is added. A save that stops between the two leaves both, and the
next one finishes. The conversation had that sound before, so no refusal later in the save takes it back. Under a legal hold
nothing is written or erased, and the piece stays owed as `held`.

If the staged copy is gone, an object that holds both the deleted card's time and other time stays: it can be the only copy.
A save that ends because sync is off or the person is on the leave-out list doesn't list anything. What an earlier broken-off
save left there is not erased by it.

This covers what a save stores and what it has not had recorded yet.
[Tests](../../../tests/unit/test_go_session_audio_deleted_card.py) read every stored object back.
