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
The session stays owed. Release workerd before the Python services. [Refresh tests](../../../../backend-go/cmd/workerd/session_audio_list_test.go) cover a changed
list between claim and save and a damaged replacement.

`omi_go_session_audio_missing_newest_upload_seconds` is the upload time of the newest staged copy a saver found missing.
Compare it with the time of the last known loss: anything later is a new one.

A recording keeps the lines of a card its owner deleted, and `deleted_spans` says when that card was. A save stores nothing
of them. A piece that lies beside a deleted card is stored line by line, without the pauses. While a deletion's cut isn't
written yet the save waits. When a card is deleted during a save, the save takes back what `workerd` hasn't recorded and the
next one stores what is left. Audio recorded as saved before the deletion is not changed here.
[Tests](../../../tests/unit/test_go_session_audio_deleted_card.py) read every stored object back.
