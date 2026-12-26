# Playback saves near staging expiry

The sampler leader advances due saves with unheld staging files older than nine days. A full claim still
reserves 48 places for recordings published in the last day. What the saver may not claim (the leave-out list, an owner
who refused storage) is not advanced, and nothing is while the list is missing or invalid. The chart keeps saving off by
default.

Use [the saver runbook](../../runbooks/batch-runtime-ramp.md#pull-playback-saves-on-spare-batch-cpu)
to mount the leave-out Secret before enabling `pull_listed`. Workerd checks each claim, page, hand-back and
settlement. The saver's key works only in this mode: after a switch to `off` a saver still at work gets 401, and its
sessions stay owed. [Refresh tests](../../../../backend-go/cmd/workerd/session_audio_list_test.go) cover a changed
list between claim and save and a damaged replacement.

`omi_go_session_audio_missing_newest_upload_seconds` is the upload time of the newest staged copy a saver found missing.
Compare it with the time of the last known loss: anything later is a new one.
