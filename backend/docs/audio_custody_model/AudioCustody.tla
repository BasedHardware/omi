---------------------------- MODULE AudioCustody ----------------------------
(* What happens to one recording's audio, from the phone to its last copy.

   Audio "r" is the recording. It is published as conversation A. Conversation
   B already exists with audio "b" in its folder. M is the result of a manual
   merge. Paths below are relative to the repository root. An action is one
   write that can be seen by another process, so a worker can die between any
   two of them. Read README.md for the properties, results and assumptions. *)
EXTENDS Naturals, FiniteSets

CONSTANTS
  Workers,       \* savers that may run at once, e.g. {w1, w2}
  MaxDeaths,     \* how many times any worker may die
  MaxUploads,    \* how often the phone may send the file
  CopyDonors,    \* TRUE: a manual merge also copies donors without a receipt
  NONE

Folders == {"A", "B", "M"}
Items   == {"r", "b"}

VARIABLES
  phone,    \* the phone's file: "has" or "gone"
  proof,    \* the phone holds the server's audio receipt
  route,    \* "go": Go Batch. "wal": the original is stored as it arrived
  card,     \* the manual merge makes a v3 card
  sync,     \* the owner's cloud storage switch
  up,       \* the upload request: "idle" or "staged" (object written, no SQL)
  sent,     \* uploads so far
  staged,   \* the temporary object exists
  chunk,    \* the SQL row: "none", "pending", "complete", "purged"
  flushed,  \* SQL knows that the conversation was written
  owed,     \* sessions.audio_retry_at is set
  audio,    \* session_chunks.audio_state
  saver,    \* per worker: [pc, to]
  late,     \* <<folder, item>> writes sent to storage and not yet answered
  fold,     \* folder -> items: the lasting copies
  orig,     \* the stored original of the "wal" route
  conv,     \* "none", "live", "merging", "moved" (a redirect), "gone"
  to,       \* where a moved row points
  donor,    \* the automatic merge of A into B: "no", "owed", "copied"
  job,      \* the manual merge: "none", "copy", "made", "sealed", "back", "done"
  todo,     \* folders the manual merge still has to copy or remove
  del,      \* the owner's delete: [pc, ids, left]
  tomb,     \* conversations with a deletion mark
  pass,     \* folders that are owed a later erasure
  acct,     \* "open", "closed" (deletion asked for), "wiped"
  deaths

vars == <<phone, proof, route, card, sync, up, sent, staged, chunk, flushed,
          owed, audio, saver, late, fold, orig, conv, to, donor, job, todo,
          del, tomb, pass, acct, deaths>>

(* Groups that most actions leave alone. *)
phoneV  == <<phone, proof, route, card>>
intakeV == <<up, sent, staged, chunk, flushed>>
saveV   == <<owed, audio, saver>>
rowV    == <<conv, to, donor>>
jobV    == <<job, todo>>
delV    == <<del, tomb, pass, acct>>

Idle == [pc |-> "idle", to |-> NONE]

Init ==
  /\ phone = "has" /\ proof = FALSE /\ route \in {"go", "wal"} /\ card \in BOOLEAN
  /\ sync = TRUE /\ up = "idle" /\ sent = 0 /\ staged = FALSE /\ chunk = "none"
  /\ flushed = FALSE /\ owed = FALSE /\ audio = "null"
  /\ saver = [w \in Workers |-> Idle] /\ late = {}
  /\ fold = [f \in Folders |-> IF f = "B" THEN {"b"} ELSE {}] /\ orig = FALSE
  /\ conv = [f \in Folders |-> IF f = "B" THEN "live" ELSE "none"]
  /\ to = [f \in Folders |-> NONE] /\ donor = "no" /\ job = "none" /\ todo = {}
  /\ del = [pc |-> "none", ids |-> {}, left |-> {}] /\ tomb = {} /\ pass = {}
  /\ acct = "open" /\ deaths = 0

Open == acct = "open"
RECURSIVE Chain(_, _)
Chain(f, n) == IF n > 0 /\ conv[f] = "moved" THEN Chain(to[f], n - 1) ELSE f
End(f) == Chain(f, 3)                      \* the row a redirect leads to
Donors(x) == {d \in Folders \ {x} : conv[d] = "moved" /\ End(d) = x}
Quiet == del.pc \in {"none", "done"}       \* no delete is running
Forget == ~Open \/ ~sync \/ {"A", End("A")} \cap tomb # {}   \* the person asked to forget r

-----------------------------------------------------------------------------
(* PHONE AND INTAKE *)

(* The object is written before the SQL row, under the owner's shared lock:
   backend-go/internal/session/ingest.go:153,238
   backend-go/internal/adapters/sessionprivacy/purge.go:57 *)
Stage ==
  /\ route = "go" /\ phone = "has" /\ up = "idle" /\ chunk = "none" /\ sent < MaxUploads
  /\ Open /\ sync /\ "A" \notin tomb
  /\ up' = "staged" /\ staged' = TRUE /\ sent' = sent + 1
  /\ UNCHANGED <<phoneV, sync, chunk, flushed, saveV, late, fold, orig, rowV, jobV, delV, deaths>>

(* backend-go/internal/session/ingest.go:164 *)
Admit ==
  /\ up = "staged" /\ up' = "idle" /\ chunk' = "pending"
  /\ UNCHANGED <<phoneV, sync, sent, staged, flushed, saveV, late, fold, orig, rowV, jobV, delV, deaths>>

IntakeDies ==
  /\ up = "staged" /\ deaths < MaxDeaths /\ up' = "idle" /\ deaths' = deaths + 1
  /\ UNCHANGED <<phoneV, sync, sent, staged, chunk, flushed, saveV, late, fold, orig, rowV, jobV, delV>>

(* The other route stores and verifies the original, then settles:
   backend/utils/other/storage.py:2808-2838
   backend/database/record_wal_handoff.py:463 *)
StoreOriginal ==
  /\ route = "wal" /\ phone = "has" /\ Open /\ sync /\ "A" \notin tomb /\ conv["A"] = "none"
  /\ orig' = TRUE /\ conv' = [conv EXCEPT !["A"] = "live"]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, to, donor, jobV, delV, deaths>>

(* The phone polls. Only `original_stored` gives it audio evidence. A Go Batch
   job that completed does not: backend/database/record_wal_handoff.py:539
   app/lib/services/wals/wal_job_reconciliation.dart:218,262 *)
Poll ==
  /\ orig /\ ~proof /\ proof' = TRUE
  /\ UNCHANGED <<phone, route, card, sync, intakeV, saveV, late, fold, orig, rowV, jobV, delV, deaths>>

(* app/lib/services/wals/wal.dart:977
   app/lib/services/wals/local_audio_retention.dart:31
   app/lib/services/wals/local_wal_sync.dart:2907 *)
PhoneCleans ==
  /\ proof /\ phone = "has" /\ phone' = "gone"
  /\ UNCHANGED <<proof, route, card, sync, intakeV, saveV, late, fold, orig, rowV, jobV, delV, deaths>>

(* The engine settles the chunk and keeps the staged object:
   backend-go/internal/adapters/sessionstore/settle.go:61 *)
Transcribe ==
  /\ chunk = "pending" /\ staged /\ chunk' = "complete"
  /\ UNCHANGED <<phoneV, sync, up, sent, staged, flushed, saveV, late, fold, orig, rowV, jobV, delV, deaths>>

(* The conversation is written to Firestore first:
   backend-go/internal/adapters/sessionstore/publication.go:395 *)
Flush ==
  /\ chunk = "complete" /\ ~flushed /\ conv["A"] = "none" /\ Open /\ "A" \notin tomb
  /\ conv' = [conv EXCEPT !["A"] = "live"]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, to, donor, jobV, delV, deaths>>

(* Then SQL records it, and owes the save in the same transaction:
   backend-go/internal/adapters/sessionstore/publication.go:416
   backend-go/internal/adapters/sessionstore/audio.go:60 *)
Flushed ==
  /\ chunk = "complete" /\ ~flushed /\ conv["A"] # "none"
  /\ flushed' = TRUE /\ owed' = TRUE
  /\ UNCHANGED <<phoneV, sync, up, sent, staged, chunk, audio, saver, late, fold, orig, rowV, jobV, delV, deaths>>

(* Storage deletes the staged object by age, after a week or more. Every retry
   here runs within minutes, so the age comes only when nothing waits for the
   object: backend-go/internal/adapters/sessionstore/cover.go:33 *)
Expire ==
  /\ staged /\ up = "idle" /\ chunk \in {"none", "complete"} /\ (chunk = "complete" => flushed)
  /\ ~owed /\ \A w \in Workers : saver[w].pc = "idle"
  /\ staged' = FALSE
  /\ UNCHANGED <<phoneV, sync, up, sent, chunk, flushed, saveV, late, fold, orig, rowV, jobV, delV, deaths>>

-----------------------------------------------------------------------------
(* SAVING THE LASTING COPY: backend/utils/batch_pipeline/go_session_audio.py *)

(* _target, line 111: whose folder gets the audio. *)
Target ==
  LET e == End("A") IN
  IF "A" \in tomb \/ conv["A"] \in {"none", "gone"} THEN <<"gone", "A">>
  ELSE IF e \in tomb \/ conv[e] \in {"none", "gone"} THEN <<"unresolved", "A">>
  ELSE IF conv[e] = "merging" THEN <<"merging", e>> ELSE <<"live", e>>

Settle(state) == audio' = state /\ owed' = FALSE

(* A due save starts. Another may still run when the first took too long:
   backend-go/internal/adapters/sessionstore/audio.go:76. A target that is
   merging or cannot be found leaves the save owed, and it is asked again. *)
SaveStart(w) ==
  /\ owed /\ saver[w].pc = "idle" /\ Open
  /\ CASE Target[1] = "gone" -> Settle("gone") /\ UNCHANGED saver
       [] Target[1] = "live" /\ card /\ Target[2] = "M" -> Settle("unlisted_card") /\ UNCHANGED saver
       [] Target[1] = "live" /\ ~sync -> Settle("sync_off") /\ UNCHANGED saver
       [] Target[1] = "live" /\ ~staged -> Settle("staged_missing") /\ UNCHANGED saver
       [] Target[1] = "live" /\ sync /\ staged /\ ~(card /\ Target[2] = "M") ->
            saver' = [saver EXCEPT ![w] = [pc |-> "owe", to |-> Target[2]]] /\ UNCHANGED <<owed, audio>>
       [] OTHER -> FALSE
  /\ UNCHANGED <<phoneV, sync, intakeV, late, fold, orig, rowV, jobV, delV, deaths>>

(* The switch is read again, then a later erasure is owed before the upload:
   lines 312-314 *)
SaveOwe(w) ==
  /\ saver[w].pc = "owe"
  /\ IF ~sync THEN Settle("sync_off") /\ saver' = [saver EXCEPT ![w] = Idle] /\ UNCHANGED pass
     ELSE /\ saver' = [saver EXCEPT ![w].pc = "put"] /\ pass' = pass \cup {saver[w].to}
          /\ UNCHANGED <<owed, audio>>
  /\ UNCHANGED <<phoneV, sync, intakeV, late, fold, orig, rowV, jobV, del, tomb, acct, deaths>>

(* The account fence is read, then the write is sent. It can land at any later
   time: backend/utils/batch_pipeline/piece_audio.py:106 *)
SavePut(w) ==
  /\ saver[w].pc = "put"
  /\ IF Open THEN late' = late \cup {<<saver[w].to, "r">>} /\ saver' = [saver EXCEPT ![w].pc = "check"]
             ELSE saver' = [saver EXCEPT ![w] = Idle] /\ UNCHANGED late
  /\ UNCHANGED <<phoneV, sync, intakeV, owed, audio, fold, orig, rowV, jobV, delV, deaths>>

Land(l) ==
  /\ l \in late /\ late' = late \ {l} /\ fold' = [fold EXCEPT ![l[1]] = @ \cup {l[2]}]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, orig, rowV, jobV, delV, deaths>>

(* _moved, line 361: only a target that is still live and the same is recorded. *)
SaveCheck(w) ==
  /\ saver[w].pc = "check" /\ <<saver[w].to, "r">> \notin late
  /\ saver' = [saver EXCEPT ![w] = Idle]
  /\ IF Target = <<"live", saver[w].to>> /\ chunk # "purged"
     THEN Settle("saved") ELSE UNCHANGED <<owed, audio>>
  /\ UNCHANGED <<phoneV, sync, intakeV, late, fold, orig, rowV, jobV, delV, deaths>>

SaverDies(w) ==
  /\ saver[w].pc # "idle" /\ deaths < MaxDeaths
  /\ saver' = [saver EXCEPT ![w] = Idle] /\ deaths' = deaths + 1
  /\ UNCHANGED <<phoneV, sync, intakeV, owed, audio, late, fold, orig, rowV, jobV, delV>>

SyncOff ==
  /\ sync /\ sync' = FALSE
  /\ UNCHANGED <<phoneV, intakeV, saveV, late, fold, orig, rowV, jobV, delV, deaths>>

-----------------------------------------------------------------------------
(* MERGES. Scope: a conversation is not merged and deleted at the same time. *)

(* An automatic merge joins the words and leaves a redirect in one commit:
   backend/database/smart_merge.py:325 *)
Absorb ==
  /\ conv["A"] = "live" /\ conv["B"] = "live" /\ ~orig /\ Open /\ Quiet
  /\ conv' = [conv EXCEPT !["A"] = "moved"] /\ to' = [to EXCEPT !["A"] = "B"] /\ donor' = "owed"
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, jobV, delV, deaths>>

(* The donor's audio is copied afterwards, then a receipt is written. A retry
   repeats both: backend/utils/conversations/smart_merge.py:849,859 *)
DonorCopy ==
  /\ donor = "owed" /\ conv["A"] = "moved" /\ to["A"] = "B" /\ conv["B"] \in {"live", "merging"} /\ Open
  /\ ~(fold["A"] \subseteq fold["B"])
  /\ fold' = [fold EXCEPT !["B"] = @ \cup fold["A"]]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, orig, rowV, jobV, delV, deaths>>
DonorReceipt ==
  /\ donor = "owed" /\ conv["A"] = "moved" /\ to["A"] = "B" /\ Open
  /\ fold["A"] \subseteq fold["B"] /\ donor' = "copied"
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, conv, to, jobV, delV, deaths>>

Sources == {f \in {"A", "B"} : conv[f] = "merging"}

(* The person merges B with A, or, if A is already part of B, with another
   conversation that has no audio. A row with a stored original is refused:
   backend/database/conversation_merge_jobs.py:71,123 *)
MergeAdmit ==
  /\ job = "none" /\ Open /\ Quiet /\ ~orig /\ conv["B"] = "live" /\ conv["A"] \in {"live", "moved"}
  /\ LET s == {"B"} \cup (IF conv["A"] = "live" THEN {"A"} ELSE {}) IN
     /\ conv' = [f \in Folders |-> IF f \in s THEN "merging" ELSE conv[f]]
     /\ todo' = s \cup (IF CopyDonors /\ "A" \notin s /\ donor # "copied" THEN {"A"} ELSE {})
  /\ job' = "copy"
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, to, donor, delV, deaths>>

(* backend/utils/conversations/merge_conversations.py:327 *)
MergeCopy(f) ==
  /\ job = "copy" /\ f \in todo /\ Open
  /\ fold' = [fold EXCEPT !["M"] = @ \cup fold[f]] /\ todo' = todo \ {f}
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, orig, rowV, job, delV, deaths>>

(* merge_conversations.py:453 *)
MergeCreate ==
  /\ job = "copy" /\ todo = {} /\ job' = "made" /\ conv' = [conv EXCEPT !["M"] = "live"]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, to, donor, todo, delV, deaths>>

(* From this commit on a dead merge is resumed and not rolled back:
   backend/database/review_overlay_merge.py:58 *)
MergeSeal ==
  /\ job = "made" /\ Open /\ job' = "sealed" /\ todo' = Sources \cup Donors("B")
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, rowV, delV, deaths>>

(* The source's folder goes first, then its row: merge_conversations.py:1288,
   1311. A row Go published stays as a redirect, any other is removed:
   backend/database/go_conversation_purge.py:153,157. The row's commit owes
   the later erasures: backend/database/session_audio_purge_jobs.py:82 *)
Row == [A |-> "row A", B |-> "row B", M |-> "row M"]   \* in todo once the folder is erased
MergeErase(f) ==
  /\ job = "sealed" /\ f \in todo /\ todo' = (todo \ {f}) \cup {Row[f]}
  /\ fold' = [fold EXCEPT ![f] = {}]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, orig, rowV, job, delV, deaths>>
MergeDrop(f) ==
  /\ job = "sealed" /\ Row[f] \in todo /\ Open
  /\ conv' = [conv EXCEPT ![f] = IF f = "A" THEN "moved" ELSE "gone"]
  /\ to' = [to EXCEPT ![f] = IF f = "A" THEN "M" ELSE NONE]
  /\ pass' = pass \cup {f} /\ todo' = todo \ {Row[f]}
  /\ job' = IF todo = {Row[f]} THEN "done" ELSE job
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, donor, del, tomb, acct, deaths>>

(* A worker dies before the seal, possibly with a copy still on its way. The
   sweeper removes the target, then releases the sources:
   conversation_merge_jobs.py:252,317 and merge_conversations.py:1318 *)
MergeDies ==
  /\ job \in {"copy", "made"} /\ deaths < MaxDeaths /\ deaths' = deaths + 1 /\ job' = "back"
  /\ late' = late \cup {<<"M", i>> : i \in UNION {fold[f] : f \in todo}} /\ todo' = {}
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, fold, orig, rowV, delV>>
MergeBack ==
  /\ job = "back" /\ Open /\ job' = "done" /\ pass' = pass \cup {"M"}
  /\ fold' = [fold EXCEPT !["M"] = {}]
  /\ conv' = [f \in Folders |-> IF f = "M" THEN "gone" ELSE IF conv[f] = "merging" THEN "live" ELSE conv[f]]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, orig, to, donor, todo, del, tomb, acct, deaths>>

-----------------------------------------------------------------------------
(* DELETING *)

(* The mark and the later erasures share one commit:
   backend/routers/conversations.py:2637,2726
   backend/database/conversation_tombstones.py:365 *)
Delete(x) ==
  /\ del.pc = "none" /\ Open /\ conv[x] = "live" /\ job \in {"none", "done"}
  /\ LET ids == {x} \cup Donors(x) IN
     del' = [pc |-> "folders", ids |-> ids, left |-> ids] /\ pass' = pass \cup ids
  /\ tomb' = tomb \cup {x}
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, rowV, jobV, acct, deaths>>

(* Each folder, donors with their own mark: backend/utils/other/storage.py:3054
   backend/utils/conversations/merge_conversations.py:1137. A dead worker's
   delete is run again from the start, and every step can be repeated. *)
DeleteFolder(f) ==
  /\ del.pc = "folders" /\ f \in del.left /\ del' = [del EXCEPT !.left = @ \ {f}]
  /\ fold' = [fold EXCEPT ![f] = {}] /\ tomb' = tomb \cup {f}
  /\ orig' = (orig /\ f # "A")
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, rowV, jobV, pass, acct, deaths>>
DeleteRows ==
  /\ del.pc = "folders" /\ del.left = {}
  /\ conv' = [f \in Folders |-> IF f \in del.ids THEN "gone" ELSE conv[f]]
  /\ del' = [del EXCEPT !.pc = "notice"]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, to, donor, jobV, tomb, pass, acct, deaths>>

(* The owed notice makes Go erase the staged object and close the session. The
   owner's lock keeps it out while an upload runs:
   backend/database/go_conversation_purge.py:162
   backend-go/internal/adapters/sessionprivacy/purge.go:218 *)
GoPurge ==
  /\ del.pc = "notice" /\ up = "idle" /\ del' = [del EXCEPT !.pc = "later"]
  /\ IF "A" \in del.ids
     THEN staged' = FALSE /\ chunk' = "purged" /\ owed' = FALSE
     ELSE UNCHANGED <<staged, chunk, owed>>
  /\ UNCHANGED <<phoneV, sync, up, sent, flushed, audio, saver, late, fold, orig, rowV, jobV, tomb, pass, acct, deaths>>

(* An erasure an hour and a day later. A write must land before the last one:
   backend/database/session_audio_purge_jobs.py:38,123,151 *)
LaterErase(f) ==
  /\ f \in pass /\ (\A i \in Items : <<f, i>> \notin late)
  /\ \A w \in Workers : saver[w].pc # "idle" => saver[w].to # f
  /\ (f \in del.ids => del.pc \in {"later", "done"}) /\ (Open \/ acct = "wiped")
  /\ job \in {"none", "done"} /\ pass' = pass \ {f}
  /\ fold' = [fold EXCEPT ![f] = IF conv[f] = "gone" THEN {} ELSE @]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, orig, rowV, jobV, del, tomb, acct, deaths>>
DeleteDone ==
  /\ del.pc = "later" /\ del.ids \cap pass = {} /\ del' = [del EXCEPT !.pc = "done"]
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, rowV, jobV, tomb, pass, acct, deaths>>

(* The request closes the account to every new write. The wipe follows, and it
   verifies that each prefix is empty: backend/utils/other/storage.py:187,252
   backend/database/user_data_deletion.py:140 *)
CloseAccount ==
  /\ Open /\ acct' = "closed"
  /\ UNCHANGED <<phoneV, sync, intakeV, saveV, late, fold, orig, rowV, jobV, del, tomb, pass, deaths>>
Wipe ==
  /\ acct = "closed" /\ up = "idle" /\ acct' = "wiped"
  /\ fold' = [f \in Folders |-> {}] /\ orig' = FALSE /\ staged' = FALSE /\ chunk' = "purged" /\ owed' = FALSE
  /\ conv' = [f \in Folders |-> "gone"] /\ tomb' = {} /\ job' = "done" /\ todo' = {}
  /\ del' = [del EXCEPT !.pc = "done"]
  /\ pass' = pass \cup {l[1] : l \in late}     \* or the check a week later: account_deletion_recheck.py
  /\ UNCHANGED <<phoneV, sync, up, sent, flushed, audio, saver, late, to, donor, deaths>>

-----------------------------------------------------------------------------
(* What servers do on their own. Each group keeps going while it can. *)
Intake    == Admit \/ Transcribe \/ Flush \/ Flushed
DonorSync == DonorCopy \/ DonorReceipt
Merge     == MergeCreate \/ MergeSeal \/ MergeBack \/ \E f \in Folders : MergeCopy(f) \/ MergeErase(f) \/ MergeDrop(f)
Erase     == DeleteRows \/ GoPurge \/ DeleteDone \/ \E f \in Folders : DeleteFolder(f)
Save(w)   == SaveStart(w) \/ SaveOwe(w) \/ SavePut(w) \/ SaveCheck(w)
Landing   == \E l \in Folders \X Items : Land(l)
Later     == \E f \in Folders : LaterErase(f)
Steps     == Intake \/ DonorSync \/ Merge \/ Erase \/ Wipe \/ Landing \/ Later \/ \E w \in Workers : Save(w)
Choices ==          \* what people, phones, clocks and failures may do
  \/ Stage \/ StoreOriginal \/ Poll \/ PhoneCleans \/ SyncOff \/ Absorb \/ MergeAdmit
  \/ CloseAccount \/ Expire \/ IntakeDies \/ MergeDies
  \/ \E w \in Workers : SaverDies(w)
  \/ \E x \in Folders : Delete(x)
Next == Steps \/ Choices
Spec == /\ Init /\ [][Next]_vars
        /\ WF_vars(Intake) /\ WF_vars(DonorSync) /\ WF_vars(Merge) /\ WF_vars(Erase) /\ WF_vars(Wipe)
        /\ WF_vars(Landing) /\ WF_vars(Later) /\ \A w \in Workers : WF_vars(Save(w))

-----------------------------------------------------------------------------
(* PROPERTIES *)
Lasting == orig \/ \E f \in Folders : "r" \in fold[f]
Holds(f, i) == i \in fold[f]

(* 1. The phone never gives up its file before the server has a lasting copy. *)
PhoneWaits == [][(phone' = "gone" /\ phone = "has") => (Lasting \/ Forget)]_vars

(* 2. A temporary copy never expires as the only one. *)
NeverLast == [][Expire => (phone = "has" \/ Lasting \/ Forget)]_vars
(* 2, stricter: not even while the phone still has its file. *)
ServerKeepsOne == [][(Expire /\ audio # "null") => (Lasting \/ Forget)]_vars

(* 3. After a deletion there is no copy on the server, and none appears. The
   deleted folders are empty once its own later erasures ran, every other one
   once theirs did: a merge that was rolled back owes one for its target. *)
Forgotten ==
  /\ del.pc = "done" /\ acct = "open" => \A f \in del.ids : fold[f] = {}
  /\ del.pc = "done" /\ acct = "open" /\ "A" \in del.ids /\ pass = {} => ~Lasting /\ ~staged
  /\ acct = "wiped" /\ late = {} /\ pass = {} => ~Lasting /\ ~staged /\ \A f \in Folders : fold[f] = {}

(* 4. Nothing removes audio that a conversation still needs. B's own audio
   stays with B or with what B became, and the recording's too once saved. *)
Reach(x) == UNION {fold[f] : f \in {g \in Folders : \/ g = x
                                                    \/ conv[g] = "moved" /\ End(g) = x
                                                    \/ g = "M" /\ job = "sealed"}}
Needed ==
  acct = "open" =>
    /\ conv["B"] \in {"live", "merging"} /\ "B" \notin tomb /\ job # "sealed" => "b" \in fold["B"]
    /\ conv["M"] = "live" /\ "M" \notin tomb => "b" \in Reach("M")
    /\ audio = "saved" /\ {"A", End("A")} \cap tomb = {} => "r" \in Reach(End("A"))

(* 5. Nothing waits for ever. *)
SaveEnds   == owed ~> ~owed
MergeEnds  == (job = "copy") ~> (job = "done")
DeleteEnds == (del.pc = "folders") ~> (del.pc = "done")
DonorEnds  == (donor = "owed") ~> (donor = "copied" \/ conv["B"] = "gone")
WipeEnds   == (acct = "closed") ~> (acct = "wiped" /\ late = {} /\ pass = {})
=============================================================================
