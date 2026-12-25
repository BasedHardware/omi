# Audio custody model

`AudioCustody.tla` is an exact model of one recording's audio: the phone's file, the upload, the temporary object and
its expiry, the Go save, the lasting copy, automatic and manual merges, deletes, the storage switch, two savers at once
and workers that die between two writes. TLC visits every order of those events. Each action cites the code it stands
for; when that code changes order, change the action too.

## Run it

Needs Java and `tla2tools.jar` from the TLA+ project's releases (v1.8.0). The jar is not kept here.

    java -Xmx8g -cp tla2tools.jar tlc2.TLC -workers auto -config AudioCustody.cfg AudioCustody.tla   # safety, two savers
    java -Xmx3g -cp tla2tools.jar tlc2.TLC -workers auto -config Liveness.cfg AudioCustody.tla       # nothing waits for ever

Set `CopyDonors = FALSE` to see the audio loss that `tests/unit/test_merge_donor_audio.py` guards against.
Check `ServerKeepsOne` to see the shortest way to an expired temporary copy while the phone still has its file.

## What each property rests on

| Property | Assumption |
|---|---|
| `PhoneWaits` | The phone deletes only on `original_stored`. A finished Go Batch job is not such an answer. |
| `NeverLast` | The phone's file counts as a copy. Without it the property fails: see `ServerKeepsOne`. |
| `Forgotten` | Checked for deletes of a conversation that is not in a merge, whose steps are repeated until they succeed. A write that was already sent lands before the last later erasure, a day after the delete. |
| `Needed` | A manual merge copies folded conversations that have no copy receipt (`CopyDonors`). |
| `SaveEnds` and the other `Ends` | Retries keep running, storage and databases answer in the end, and no more than the configured number of workers die. |

Not modelled: transcripts, playback files, encryption levels, more than three conversations, a phone that is lost.
