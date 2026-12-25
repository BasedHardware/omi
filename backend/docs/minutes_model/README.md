# Model of a month of transcription minutes

`Minutes.tla` is an exact model of how one owner's minutes are counted by Go and Python together: uploads, signed
allowances, held audio and its release, reservations, settlements, failures and resends, the usage publisher, a new month, a changed
plan, a live recording of the same audio and how it writes its count, and workers that die between two steps. TLC
visits every order of those events. Each action cites the code it stands for; when that code changes order, change
the action too.

## Run it

Needs Java and `tla2tools.jar` from the TLA+ project's releases (v1.8.0). The jar is not kept here.

    java -cp tla2tools.jar tlc2.TLC -workers auto -config Minutes.cfg Minutes.tla     # what must never happen
    java -cp tla2tools.jar tlc2.TLC -workers auto -config Liveness.cfg Minutes.tla    # what must end

The first takes about ten minutes, the second about three, and both find no error. Set `Fault` in the configuration to one of these to see an error.

| `Fault` | What it breaks | Shortest order of events |
|---|---|---|
| `release_repeats` | `ChargedOnce` | live recording, month used up, its file is held, a later upload releases it, both are charged |
| `go_repeat_not_held` | `ChargedOnce` | live recording, its file arrives while minutes are left, both are charged |
| `repeat_in_the_way` | `NobodyWaitsForNothing` | two files are held, the older is long and a repeat, seconds for the other come free |
| `expired_in_the_way` | `NobodyWaitsForNothing` | the same, and the older is a hold that ran out and is not closed yet |
| `release_new_month` | `NobodyWaitsForNothing` | a file is held, an upload signed last month is admitted after midnight |
| `no_ledger`, `two_engines` | `ChargedOnce` | a finished file is sent again; Go and Python both take one file |
| `free_retry` | `UnusedComesBack` | a file fails, gives its seconds back, is sent again and transcribed without a reservation |
| `no_refund`, `refund_twice` | `UnusedComesBack` | a file fails |
| `no_add_back` | `NobodyRefusedEarly` | a file is transcribed and published, and Go takes it off the next file's seconds too |
| `unsigned` | `NobodyRefusedEarly` | the first file of the month |
| `no_cursor` | `ShownIsCharged` | two deliveries publish the same reading |
| `first_contact` | `ShownIsCharged` | an owner's first file is transcribed before publishing has a starting point |
| `local_month` | `SameMonth` | the month turns for one side |
| `live_reply` | `ChargedOnce` | a live minute is written, the reply is lost, it is written again |
| `live_last_write` | `ShownIsCharged` | a live recording's last write fails |
| `live_plan` | `NobodyRefusedEarly` | the plan cannot be read during a live recording with minutes left |
| `no_expiry` | `FileEnds` (Liveness) | a file is held and no upload brings a decision |

## What each promise rests on

- **One second is charged once** (`ChargedOnce`): a file stays with the engine that took it first, and held audio is
  compared with live recordings before it is released. Only an iPhone's audio can be compared.
- **Unused seconds come back** (`UnusedComesBack`): once per reservation. Go refuses a result with more speech than the
  clip has, so a file never needs more than it reserved.
- **Nobody is refused early** (`NobodyRefusedEarly`): Go holds a file only when transcribed and reserved seconds
  together reach the limit. Reserved seconds are clip lengths, and the app does not show them.
- **Held audio does not wait for nothing** (`NobodyWaitsForNothing`): a release that is due takes the oldest held file
  that is new, when the decision that caused it covers that file. Order counts: a newer, shorter file does not pass an
  older one that is too long. A release that fails is not repeated until the next upload or settlement.
- **Past the limit by one file** (`OverByOne`): true while only Go works, plus one for each failed file sent again.
- **The app shows what was charged** (`ShownIsCharged`, `ShownCatchesUp`): after the next delivery has published.
- **Held audio is not lost** (`FileEnds`): Go gives a hold up after six days, and the phone still has the file. Python
  keeps its holds and lists them. A new month alone does not release those: the person taps Process.

## Not closed here

- `OverByOneAlways` fails. Go cannot see what Python is running, nor Python what Go is running, so files that cross the
  limit at the same moment are all finished. Shortest order: Go admits x, Python starts y, both finish.
- `first_contact` is how `go_usage.py` works on purpose: past use is never charged when publishing starts, so an
  owner's first Go file is taken off in Go and never shown in the app.
- `go_repeat_not_held` is how Go's admission works: it compares only audio it held. A file that arrives while minutes
  are left, with audio a live recording already has, is transcribed and charged again. The edge leaves out frames that
  the phone's own frame numbers prove were captured (`utils/capture/batch_coverage.py`), when it has those numbers.
- The three `live_` faults are open in `routers/listen/runtime.py`. The run without a fault assumes that a live count
  is written exactly once and that an unreadable plan stops nobody.

Not modelled: unlimited owners, support credit, prepaid codes, buying and refunds, own provider keys, account erasure,
two phones, more than two files.
