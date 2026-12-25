------------------------------ MODULE Minutes ------------------------------
(* How one owner's transcription minutes are counted, by Go and Python together.

   One unit is some seconds. File "x" holds audio that a live recording may also have. File "y" is other audio.
   An action is one transaction or one network answer, so a worker can die between any two of them. Paths are
   relative to the repository root. Read README.md for the promises, the faults and the assumptions. *)
EXTENDS Integers, FiniteSets

CONSTANTS
  Small, Large,    \* the month's limit before and after a plan change, in either order
  Readers,         \* deliveries that may publish Go's usage at once
  MaxSends,        \* how often the phone may send each file
  MaxDeaths,       \* how many workers may die
  MaxFails,        \* how many attempts may fail for good
  MaxMoves,        \* how many plan changes
  Fault            \* "none", or one deliberate fault: see README.md

Files  == {"x", "y"}
Length == [x |-> 3, y |-> 2]   \* the clip, which Go reserves
Speech == [x |-> 1, y |-> 2]   \* the speech in it, which is charged. Go refuses more than the clip: settle.go
Months == {1, 2}
Is(f) == Fault = f

VARIABLES
  month,     \* the UTC month, as Python and the app read it
  goMonth,   \* as Go reads it
  limit,     \* what the plan allows a month
  live,      \* a live recording has the audio of x
  unsaved,   \* seconds it transcribed and has not written to Firestore
  sends,     \* per file: uploads so far
  request,   \* per file: a signed claim on its way to Go, or No
  engine,    \* per file: who took it first
  chunk,     \* per file: Go's row
  job,       \* per file: Python's state
  claim,     \* the latest signed decision Go keeps: [month, seconds]
  reserved,  \* per month: session_audio_reservations "monthly:"
  spoken,    \* per month: receipt "speech:"
  metered,   \* per month: receipt "metered:"
  used,      \* per month: Firestore's monthly usage, which the app shows
  added,     \* per month: go_published_seconds in the same document
  cursor,    \* per month: [spoken, metered] already published
  start,     \* publishing has a starting point for this owner
  reader,    \* per delivery: the receipts it read from Go, or No
  deaths, fails, moves,
  \* What really happened. No code reads these.
  charge,    \* per file: how many times its audio was charged, live included
  truth,     \* per month: seconds of speech transcribed for the owner
  wrong      \* a file was held, or a live recording stopped, although nothing explained it

vars == <<month, goMonth, limit, live, unsaved, sends, request, engine, chunk, job, claim, reserved, spoken, metered, used,
          added, cursor, start, reader, deaths, fails, moves, charge, truth, wrong>>
time  == <<month, goMonth, limit, moves>>
goV   == <<chunk, claim, reserved, spoken, metered>>
fire  == <<used, added, cursor, start, reader>>
phone == <<live, unsaved, sends, request, engine>>
luck  == <<deaths, fails>>

No      == [none |-> TRUE]
NoClaim == [month |-> 0, seconds |-> 0]
Empty   == [state |-> "none", month |-> 0, reserved |-> 0, back |-> FALSE]
Max0(n) == IF n > 0 THEN n ELSE 0
Min(a, b) == IF a < b THEN a ELSE b
Total(S, f(_)) == (IF "x" \in S THEN f("x") ELSE 0) + (IF "y" \in S THEN f("y") ELSE 0)

Init ==
  /\ month = 1 /\ goMonth = 1 /\ limit \in {Small, Large} /\ live = FALSE /\ unsaved = 0
  /\ sends = [f \in Files |-> 0] /\ request = [f \in Files |-> No] /\ engine = [f \in Files |-> "none"]
  /\ chunk = [f \in Files |-> Empty] /\ job = [f \in Files |-> "none"] /\ claim = NoClaim
  /\ reserved = [m \in Months |-> 0] /\ spoken = [m \in Months |-> 0] /\ metered = [m \in Months |-> 0]
  /\ used = [m \in Months |-> 0] /\ added = [m \in Months |-> 0]
  /\ cursor = [m \in Months |-> [spoken |-> 0, metered |-> 0]] /\ start = ~Is("first_contact")
  /\ reader = [r \in Readers |-> No] /\ deaths = 0 /\ fails = 0 /\ moves = 0
  /\ charge = [f \in Files |-> 0] /\ truth = [m \in Months |-> 0] /\ wrong = FALSE

Left(m) == Max0(limit - used[m])             \* what the app shows
Repeat(f) == f = "x" /\ live

-----------------------------------------------------------------------------
(* OUTSIDE EVENTS *)

(* Every reader takes the month from the UTC clock: allowance.go period(), database/user_usage.py,
   utils/sync/held_audio_summary.py next_utc_month_start(). A claim lives 15 minutes, so none lasts to a third. *)
NewMonth ==
  /\ month = 1 /\ month' = 2 /\ goMonth' = IF Is("local_month") THEN goMonth ELSE 2
  /\ UNCHANGED <<limit, moves, phone, job, goV, fire, luck, charge, truth, wrong>>
LateMonth ==
  /\ goMonth < month /\ goMonth' = month
  /\ UNCHANGED <<month, limit, moves, phone, job, goV, fire, luck, charge, truth, wrong>>

NewPlan ==
  /\ moves < MaxMoves /\ moves' = moves + 1 /\ limit' = IF limit = Small THEN Large ELSE Small
  /\ UNCHANGED <<month, goMonth, phone, job, goV, fire, luck, charge, truth, wrong>>

(* A live recording of x starts while minutes are left, before the phone sends the file. It writes what it used once
   a minute and once at the end: backend/routers/listen/runtime.py _flush_usage, database/user_usage.py
   update_hourly_usage. The seconds belong to the month they are written in. *)
Live ==
  /\ ~live /\ sends["x"] = 0 /\ Left(month) > 0 /\ live' = TRUE /\ unsaved' = Speech["x"]
  /\ UNCHANGED <<time, sends, request, engine, job, goV, fire, luck, charge, truth, wrong>>
LiveSave(written, again) ==
  /\ unsaved > 0 /\ unsaved' = IF again THEN unsaved ELSE 0
  /\ used' = [used EXCEPT ![month] = @ + (IF written THEN unsaved ELSE 0)]
  /\ truth' = [truth EXCEPT ![month] = @ + unsaved] /\ charge' = [charge EXCEPT !["x"] = @ + 1]
  /\ UNCHANGED <<time, live, sends, request, engine, job, goV, added, cursor, start, reader, luck, wrong>>
LiveFaults ==
  \/ Is("live_reply") /\ LiveSave(TRUE, TRUE)          \* the write landed and its reply did not
  \/ Is("live_last_write") /\ LiveSave(FALSE, FALSE)   \* the last write failed and nobody repeats it
  \/ /\ Is("live_plan") /\ live /\ Left(month) > 0     \* the plan cannot be read, which counts as no minutes left
     /\ wrong' = TRUE /\ UNCHANGED <<time, phone, job, goV, fire, luck, charge, truth>>

-----------------------------------------------------------------------------
(* THE UPLOAD *)

Finished(f) == chunk[f].state \in {"complete", "aside"} \/ job[f] = "done"

(* A file that is in a finished conversation is answered from the ledger. Otherwise it stays with the engine that
   took it first. Python compares a file with live audio at intake, also one it will hold (live_receipt_overlap.py).
   Go compares only the files it held, when it releases them. The model leaves out a repeat that Go gets while minutes
   are left, because Go charges it again: Fault "go_repeat_not_held", and README.md, "Not closed here". *)
MaySend(f, e) ==
  /\ sends[f] < MaxSends /\ request[f] = No /\ (~Finished(f) \/ Is("no_ledger"))
  /\ engine[f] \in {"none", e} \/ Is("two_engines")
  /\ ~Repeat(f) \/ (e = "go" /\ (Left(month) = 0 \/ Is("go_repeat_not_held")))

(* The edge reads usage and go_published_seconds in one document: backend/utils/subscription.py _with_go_published,
   go_session_intake.py signed_allowance. A recording signs "funded" and reserves nothing, because Python debits it:
   go_native_record.py _allowance_grant. Without a signature Go counts no minutes for a Free owner. *)
Sign(f) ==
  /\ MaySend(f, "go") /\ (chunk[f].state \in {"none", "held", "expired", "failed"} \/ Is("no_ledger"))
  /\ sends' = [sends EXCEPT ![f] = @ + 1] /\ engine' = [engine EXCEPT ![f] = "go"]
  /\ request' = [request EXCEPT ![f] =
       [month |-> month, limit |-> limit,
        seconds |-> IF Left(month) = 0 \/ Is("unsigned") THEN 0 ELSE Left(month) + (IF Is("no_add_back") THEN 0 ELSE added[month])]]
  /\ UNCHANGED <<time, live, unsaved, job, goV, fire, luck, charge, truth, wrong>>

(* settleReservedSQL: a settled chunk gives back what it did not use, once. *)
Owes(m) == {f \in Files : chunk[f].state \in {"complete", "failed"} /\ chunk[f].month = m /\ chunk[f].reserved > 0
                          /\ ~chunk[f].back}
Unused(f) == chunk[f].reserved - (IF chunk[f].state = "complete" THEN Min(chunk[f].reserved, Speech[f]) ELSE 0)
Settled(m) == IF Is("no_refund") THEN reserved[m] ELSE reserved[m] - Total(Owes(m), Unused)
Marked(m) == [f \in Files |-> IF f \in Owes(m) THEN [chunk[f] EXCEPT !.back = ~Is("refund_twice")] ELSE chunk[f]]

(* Seconds that are taken: transcribed, or reserved for a clip that is not settled. *)
Running(f) == IF chunk[f].state \in {"pending", "running"} THEN Length[f] ELSE 0
Taken(m) == truth[m] + Total({f \in Files : chunk[f].month = m}, Running)

(* backend-go/internal/adapters/sessionstore/admit.go AdmitUpload, allowance.go claimLeft and stampAdmission.
   A claim of last month is charged to last month. A failed chunk that the phone sends again keeps its month and takes
   its seconds again: handover.go reopenFailed, allowance.go retake. *)
Admit(f) ==
  LET q == request[f]
      m == q.month
      left == q.seconds - Settled(m)
      row == Marked(m)
  IN
  /\ q # No /\ request' = [request EXCEPT ![f] = No]
  /\ claim' = [month |-> m, seconds |-> q.seconds]
  /\ IF chunk[f].state = "failed"
     THEN LET again == row[f].back /\ ~Is("free_retry") IN
          /\ chunk' = [row EXCEPT ![f].state = "pending", ![f].back = @ /\ ~again]
          /\ reserved' = [n \in Months |-> (IF n = m THEN Settled(m) ELSE reserved[n])
                                          + (IF again /\ n = chunk[f].month THEN Length[f] ELSE 0)]
          /\ UNCHANGED wrong
     ELSE IF chunk[f].state \notin {"none", "expired"} /\ ~(Is("no_ledger") /\ chunk[f].state = "complete")
     THEN chunk' = row /\ reserved' = [reserved EXCEPT ![m] = Settled(m)] /\ UNCHANGED wrong
     ELSE IF left > 0
     THEN /\ chunk' = [row EXCEPT ![f] = [state |-> "pending", month |-> m, reserved |-> Length[f], back |-> FALSE]]
          /\ reserved' = [reserved EXCEPT ![m] = Settled(m) + Length[f]] /\ UNCHANGED wrong
     ELSE /\ chunk' = [row EXCEPT ![f] = [Empty EXCEPT !.state = "held"]]
          /\ reserved' = [reserved EXCEPT ![m] = Settled(m)]
          /\ wrong' = (wrong \/ Taken(m) < q.limit)
  /\ UNCHANGED <<time, live, unsaved, sends, engine, job, spoken, metered, fire, luck, charge, truth>>

(* Any other upload, here a silent one, brings the latest decision too. *)
OtherUpload ==
  /\ claim' = [month |-> month, seconds |-> IF Left(month) = 0 THEN 0 ELSE Left(month) + added[month]] /\ claim' # claim
  /\ UNCHANGED <<time, phone, job, chunk, reserved, spoken, metered, fire, luck, charge, truth, wrong>>

LoseRequest(f) ==   \* the edge dies, or Go never gets the request
  /\ request[f] # No /\ deaths < MaxDeaths /\ deaths' = deaths + 1 /\ request' = [request EXCEPT ![f] = No]
  /\ UNCHANGED <<time, live, unsaved, sends, engine, job, goV, fire, fails, charge, truth, wrong>>

-----------------------------------------------------------------------------
(* GO *)

ForgetClaim ==      \* claimTTL
  /\ claim # NoClaim /\ claim' = NoClaim
  /\ UNCHANGED <<time, phone, job, chunk, reserved, spoken, metered, fire, luck, charge, truth, wrong>>

(* release_settled.go releaseFitting, after an upload and after a settlement *)
Release(f) ==
  LET m == goMonth
      row == Marked(m)
      copy == Repeat(f) /\ ~Is("release_repeats")
  IN
  /\ chunk[f].state = "held" /\ claim.month = m
  /\ claim.seconds - Settled(m) >= Length[f]
  /\ chunk' = [row EXCEPT ![f] = IF copy THEN [@ EXCEPT !.state = "aside"]
                                 ELSE [state |-> "pending", month |-> m, reserved |-> Length[f], back |-> FALSE]]
  /\ reserved' = [reserved EXCEPT ![m] = Settled(m) + (IF copy THEN 0 ELSE Length[f])]
  /\ UNCHANGED <<time, phone, job, claim, spoken, metered, fire, luck, charge, truth, wrong>>

Expire(f) ==        \* the six days of a hold end, compute.go expireClaims
  /\ chunk[f].state = "held" /\ ~Is("no_expiry") /\ chunk' = [chunk EXCEPT ![f].state = "expired"]
  /\ UNCHANGED <<time, phone, job, claim, reserved, spoken, metered, fire, luck, charge, truth, wrong>>

Lease(f) ==
  /\ chunk[f].state = "pending" /\ chunk' = [chunk EXCEPT ![f].state = "running"]
  /\ UNCHANGED <<time, phone, job, claim, reserved, spoken, metered, fire, luck, charge, truth, wrong>>
GoDies(f) ==
  /\ chunk[f].state = "running" /\ deaths < MaxDeaths /\ deaths' = deaths + 1
  /\ chunk' = [chunk EXCEPT ![f].state = "pending"]
  /\ UNCHANGED <<time, phone, job, claim, reserved, spoken, metered, fire, fails, charge, truth, wrong>>
GoFails(f) ==
  /\ chunk[f].state = "running" /\ fails < MaxFails /\ fails' = fails + 1
  /\ chunk' = [chunk EXCEPT ![f].state = "failed"]
  /\ UNCHANGED <<time, phone, job, claim, reserved, spoken, metered, fire, deaths, charge, truth, wrong>>

(* settle.go settle and recordSpeech, one transaction. The month is the one the chunk was admitted in. *)
Settle(f) ==
  LET m == chunk[f].month IN
  /\ chunk[f].state = "running" /\ chunk' = [chunk EXCEPT ![f].state = "complete"]
  /\ spoken' = [spoken EXCEPT ![m] = @ + Speech[f]] /\ metered' = [metered EXCEPT ![m] = @ + Speech[f]]
  /\ truth' = [truth EXCEPT ![m] = @ + Speech[f]] /\ charge' = [charge EXCEPT ![f] = @ + 1]
  /\ UNCHANGED <<time, phone, job, claim, reserved, fire, luck, wrong>>

-----------------------------------------------------------------------------
(* PUBLISHING GO'S USAGE: backend/utils/batch_pipeline/go_usage.py *)

Read(r) ==
  /\ reader[r] = No
  /\ \E m \in Months : spoken[m] # cursor[m].spoken
  /\ reader' = [reader EXCEPT ![r] = [spoken |-> spoken, metered |-> metered]]
  /\ UNCHANGED <<time, phone, job, goV, used, added, cursor, start, luck, charge, truth, wrong>>

(* One transaction debits the difference from the cursor it reads. The first contact debits nothing. *)
Publish(r) ==
  LET q == reader[r]
      more(m) == IF Is("no_cursor") THEN q.spoken[m] ELSE Max0(q.spoken[m] - cursor[m].spoken)
      moreMetered(m) == Max0(q.metered[m] - cursor[m].metered)
  IN
  /\ q # No /\ reader' = [reader EXCEPT ![r] = No] /\ start' = TRUE
  /\ cursor' = [m \in Months |-> [spoken  |-> cursor[m].spoken + Max0(q.spoken[m] - cursor[m].spoken),
                                  metered |-> cursor[m].metered + moreMetered(m)]]
  /\ used' = IF start THEN [m \in Months |-> used[m] + more(m)] ELSE used
  /\ added' = IF start THEN [m \in Months |-> added[m] + (IF more(m) > 0 THEN moreMetered(m) ELSE 0)] ELSE added
  /\ UNCHANGED <<time, phone, job, goV, luck, charge, truth, wrong>>
ReaderDies(r) ==
  /\ reader[r] # No /\ deaths < MaxDeaths /\ deaths' = deaths + 1 /\ reader' = [reader EXCEPT ![r] = No]
  /\ UNCHANGED <<time, phone, job, goV, used, added, cursor, start, fails, charge, truth, wrong>>

-----------------------------------------------------------------------------
(* PYTHON: backend/utils/stt_cap_dispatch.py sync_admission, allowance_hold.py, processing_backlog.py *)

Queue(f) ==
  /\ MaySend(f, "py") /\ job[f] \in {"none", "failed"}
  /\ sends' = [sends EXCEPT ![f] = @ + 1] /\ engine' = [engine EXCEPT ![f] = "py"]
  /\ job' = [job EXCEPT ![f] = "queued"]
  /\ UNCHANGED <<time, live, unsaved, request, goV, fire, luck, charge, truth, wrong>>
Start(f) ==
  /\ job[f] = "queued" /\ job' = [job EXCEPT ![f] = IF Left(month) > 0 THEN "running" ELSE "held"]
  /\ UNCHANGED <<time, phone, goV, fire, luck, charge, truth, wrong>>
PyDies(f) ==
  /\ job[f] = "running" /\ deaths < MaxDeaths /\ deaths' = deaths + 1 /\ job' = [job EXCEPT ![f] = "queued"]
  /\ UNCHANGED <<time, phone, goV, fire, fails, charge, truth, wrong>>
PyFails(f) ==
  /\ job[f] = "running" /\ fails < MaxFails /\ fails' = fails + 1 /\ job' = [job EXCEPT ![f] = "failed"]
  /\ UNCHANGED <<time, phone, goV, fire, deaths, charge, truth, wrong>>
(* The debit and the ledger row are one transaction: database/batch_pipeline_projection_usage.py *)
Save(f) ==
  /\ job[f] = "running" /\ job' = [job EXCEPT ![f] = "done"]
  /\ used' = [used EXCEPT ![month] = @ + Speech[f]] /\ truth' = [truth EXCEPT ![month] = @ + Speech[f]]
  /\ charge' = [charge EXCEPT ![f] = @ + 1]
  /\ UNCHANGED <<time, phone, goV, added, cursor, start, reader, luck, wrong>>
(* The person taps Process, or a larger plan releases the audio. A new month alone does not. *)
Process(f) ==
  /\ job[f] = "held" /\ Left(month) > 0
  /\ job' = [job EXCEPT ![f] = "queued"]
  /\ UNCHANGED <<time, phone, goV, fire, luck, charge, truth, wrong>>

-----------------------------------------------------------------------------
Next ==
  \/ NewMonth \/ LateMonth \/ NewPlan \/ Live \/ LiveSave(TRUE, FALSE) \/ LiveFaults \/ ForgetClaim \/ OtherUpload
  \/ \E f \in Files : Sign(f) \/ Admit(f) \/ LoseRequest(f) \/ Release(f) \/ Expire(f) \/ Lease(f) \/ GoDies(f)
       \/ GoFails(f) \/ Settle(f) \/ Queue(f) \/ Start(f) \/ PyDies(f) \/ PyFails(f) \/ Save(f) \/ Process(f)
  \/ \E r \in Readers : Read(r) \/ Publish(r) \/ ReaderDies(r)
Spec == Init /\ [][Next]_vars

-----------------------------------------------------------------------------
(* THE PROMISES *)

ChargedOnce == \A f \in Files : charge[f] <= 1

Kept(f) == IF chunk[f].state = "complete" THEN Min(Speech[f], Length[f])
           ELSE IF chunk[f].state \in {"pending", "running"} /\ ~chunk[f].back THEN Length[f] ELSE 0
UnusedComesBack == \A m \in Months :
  Settled(m) = Total({f \in Files : chunk[f].month = m}, Kept)

NobodyRefusedEarly == ~wrong

(* Go reserves, so its files pass the limit by one at most, and by one more for a failed file that is sent again:
   it was accepted once and is not refused later. Python debits when it has the words and neither engine sees what
   the other is running, so with Python or a live recording it is one file for each that runs. *)
Longest == 3
Over(m, n) == moves > 0 \/ Taken(m) < limit + n * Longest
OverByOne == (~live /\ \A f \in Files : engine[f] # "py") => \A m \in Months : Over(m, 1 + fails)
OverByOneAlways == \A m \in Months : Over(m, 1)

SameMonth == month = goMonth

(* What the app shows, and what a delivery still has to publish, is what was charged. *)
ShownIsCharged == \A m \in Months : used[m] + spoken[m] - cursor[m].spoken = truth[m]

-----------------------------------------------------------------------------
(* WHAT MUST END. Workers keep running; the phone, the person, the calendar and failures owe nothing. *)

Fair ==
  /\ \A f \in Files : /\ WF_vars(Admit(f)) /\ WF_vars(Expire(f)) /\ WF_vars(Lease(f)) /\ WF_vars(Settle(f))
                      /\ WF_vars(Start(f)) /\ WF_vars(Save(f))
  /\ \A r \in Readers : WF_vars(Read(r)) /\ WF_vars(Publish(r))
FairSpec == Spec /\ WF_vars(LiveSave(TRUE, FALSE)) /\ Fair

(* A file is finished, is shown as waiting by Python, or is back with the phone, which kept it. *)
FileEnds == \A f \in Files :
  (request[f] # No \/ chunk[f].state \in {"held", "pending", "running"} \/ job[f] \in {"queued", "running"})
    ~> (Finished(f) \/ job[f] \in {"held", "failed"} \/ (request[f] = No /\ chunk[f].state \in {"none", "expired", "failed"}))
ShownCatchesUp == <>[](\A m \in Months : used[m] = truth[m])
=============================================================================
