------------------------------- MODULE Words -------------------------------
(* Where the words of two recorded conversations are, while the phone still *)
(* uploads, conversations are merged by hand or by themselves, shared,      *)
(* edited, discarded, restored and deleted, and workers die.                *)
(* Paths are relative to backend/ unless they start with backend-go/.       *)
(*                                                                          *)
(* An action is one commit that another process can see, so a worker can    *)
(* die between any two of them. Every step reads its rows in the            *)
(* transaction that writes, unless the comment says otherwise.              *)
EXTENDS Naturals, FiniteSets

CONSTANTS
    MaxDeaths,        \* worker deaths and lost leases in one run
    \* The code as it is has all of these TRUE. FALSE puts one old fault back.
    KeepRedirect,     \* a merged source always leads to the merged conversation
    LateSeesSeal,     \* late words go past a source whose words the merge took
    SealSeesDelete,   \* the merge looks for deleted sources when it takes words
    RefuseHeld,       \* a delete is refused while a merge keeps the words twice
    MarkLeft,         \* a source left behind by a deleted merge is marked too
    \* Deliberate faults that the code never had.
    SealComparesWords,\* the merge starts again when a source gained words
    CascadeDonors     \* deleting a conversation deletes what was merged into it

Src  == {"a", "b"}                  \* recorded conversations
Conv == Src \cup {"m", "na", "nb"}  \* m: made by the manual merge, na and nb: made for late words
Late == {"a2", "b2"}                \* words still on the phone when the recording ended
Word == {"a1", "b1"} \cup Late
New(w)  == IF w = "a2" THEN "na" ELSE "nb"
First(w) == IF w = "a2" THEN "a1" ELSE "b1"
Home(w) == IF w \in {"a1", "a2"} THEN "a" ELSE "b"
None == "-"

VARIABLES
    row,      \* none, live, hidden (discarded), redirect
    has,      \* the words stored on the row
    into,     \* sync_merged_into
    from,     \* sync_merged_from
    tomb,     \* deleted_conversations/{id} exists
    seal,     \* transcript_corrections_moved_to
    claimed,  \* status "merging" with this job's id
    closed,   \* shared or edited: takes no automatic words
    pending,  \* late words that no conversation has yet
    refused,  \* late words the server answered with "deleted"
    job,      \* idle, admitted, copied, sealed, undo, done, manual
    copy,     \* what the merge worker read, per source
    erasing,  \* deletes whose tombstone is written and whose rows are not removed yet
    gone,     \* words in a conversation when its owner deleted it
    deaths

vars == <<row, has, into, from, tomb, seal, claimed, closed, pending, refused, job, copy, erasing, gone, deaths>>

Init ==
    /\ row = [c \in Conv |-> IF c \in Src THEN "live" ELSE "none"]
    /\ has = [c \in Conv |-> CASE c = "a" -> {"a1"} [] c = "b" -> {"b1"} [] OTHER -> {}]
    /\ into = [c \in Conv |-> None] /\ from = [c \in Conv |-> {}]
    /\ tomb = [c \in Conv |-> FALSE] /\ seal = [c \in Src |-> FALSE]
    /\ claimed = [c \in Src |-> FALSE] /\ closed = [c \in Conv |-> FALSE]
    /\ pending = Late /\ refused = {} /\ job = "idle" /\ copy = [c \in Src |-> {}]
    /\ erasing = {} /\ gone = {} /\ deaths = 0

(* utils/sync/assignment.py resolve, and load for a sealed row. Go asks  *)
(* the same of its session: backend-go/internal/adapters/batchconv/          *)
(* session_close.go givenAway. Chains here have at most two steps.           *)
Next1(c) == IF row[c] = "redirect" THEN into[c]
            ELSE IF LateSeesSeal /\ c \in Src /\ seal[c] /\ row[c] # "none" THEN "m" ELSE c
End(c) == Next1(Next1(c))
Marked(c) == tomb[c] \/ tomb[Next1(c)] \/ tomb[End(c)]

---------------------------------------------------------------------------
(* Late words: the phone's upload, Go Batch, or a retry of either.          *)

(* utils/sync/assignment.py replacement onwards; session_close.go refused.          *)
LateLands(w) ==
    LET c == End(Home(w)) IN
    /\ w \in pending /\ ~Marked(Home(w)) /\ pending' = pending \ {w}
    /\ \/ /\ row[c] = "live" /\ ~closed[c]
          /\ has' = [has EXCEPT ![c] = @ \cup {w}] /\ UNCHANGED row
       \* A shared, edited or discarded conversation: its own new one (SyncAssignmentClosed, successor session).
       \* A row that is gone without a mark looks like one that was never made.
       \/ /\ row[c] # "live" \/ closed[c]
          /\ has' = [has EXCEPT ![New(w)] = {w}] /\ row' = [row EXCEPT ![New(w)] = "live"]
    /\ UNCHANGED <<into, from, tomb, seal, claimed, closed, refused, job, copy, erasing, gone, deaths>>

(* assignment.py load and resolve SyncAssignmentSuperseded; session.ErrDeleted.      *)
LateRefused(w) ==
    /\ w \in pending /\ Marked(Home(w))
    /\ pending' = pending \ {w} /\ refused' = refused \cup {w}
    /\ UNCHANGED <<row, has, into, from, tomb, seal, claimed, closed, job, copy, erasing, gone, deaths>>

---------------------------------------------------------------------------
(* What the person does.                                                    *)

(* routers/conversations.py set_conversation_visibility, or any edit   *)
Close(c) ==
    /\ row[c] = "live" /\ ~closed[c] /\ ~tomb[c]
    /\ closed' = [closed EXCEPT ![c] = TRUE]
    /\ UNCHANGED <<row, has, into, from, tomb, seal, claimed, pending, refused, job, copy, erasing, gone, deaths>>

(* The automatic discard, and routers/conversations.py execute_reprocess          *)
Hide(c) ==
    /\ row[c] = "live" /\ ~tomb[c] /\ c \in Src /\ ~claimed[c]
    /\ row' = [row EXCEPT ![c] = "hidden"]
    /\ UNCHANGED <<has, into, from, tomb, seal, claimed, closed, pending, refused, job, copy, erasing, gone, deaths>>
Restore(c) ==
    /\ row[c] = "hidden" /\ ~tomb[c]
    /\ row' = [row EXCEPT ![c] = "live"]
    /\ UNCHANGED <<has, into, from, tomb, seal, claimed, closed, pending, refused, job, copy, erasing, gone, deaths>>

(* database/conversation_tombstones.py _refuse_changed_target and           *)
(* conversation_merge_jobs.py holds_words_of: 409 while a merge that runs   *)
(* keeps the words in another row as well.                                  *)
Held(c) == IF c = "m" THEN job \in {"copied", "undo"} ELSE c \in Src /\ seal[c] /\ job = "sealed"

(* conversation_tombstones.py:record_deletion / accept_deletion             *)
Delete(c) ==
    /\ row[c] \in {"live", "hidden"} /\ ~tomb[c] /\ (RefuseHeld => ~Held(c))
    /\ tomb' = [tomb EXCEPT ![c] = TRUE] /\ erasing' = erasing \cup {c}
    /\ gone' = gone \cup has[c]
    /\ UNCHANGED <<row, has, into, from, seal, claimed, closed, pending, refused, job, copy, deaths>>

(* merge_conversations.py delete_conversation_with_sync_sources. It repeats *)
(* until it succeeds (conversation_erasure_jobs), so a death only delays it.*)
EraseDonor(c, d) ==
    /\ c \in erasing /\ CascadeDonors /\ d \in from[c] /\ row[d] # "none"
    /\ tomb' = [tomb EXCEPT ![d] = TRUE] /\ row' = [row EXCEPT ![d] = "none"] /\ has' = [has EXCEPT ![d] = {}]
    /\ UNCHANGED <<into, from, seal, claimed, closed, pending, refused, job, copy, erasing, gone, deaths>>
Erase(c) ==
    /\ c \in erasing /\ (CascadeDonors => \A d \in from[c] : row[d] = "none")
    /\ row' = [row EXCEPT ![c] = "none"] /\ has' = [has EXCEPT ![c] = {}] /\ erasing' = erasing \ {c}
    /\ UNCHANGED <<into, from, tomb, seal, claimed, closed, pending, refused, job, copy, gone, deaths>>

---------------------------------------------------------------------------
(* Automatic merge: one transaction, database/smart_merge.py absorb_conversation.    *)
(* It refuses marked, claimed, shared and edited rows.                      *)
Absorb(s, d) ==
    /\ s # d /\ {s, d} \subseteq Src
    /\ \A c \in {s, d} : row[c] = "live" /\ ~tomb[c] /\ ~claimed[c] /\ ~closed[c]
    /\ has' = [has EXCEPT ![s] = @ \cup has[d], ![d] = {}]
    /\ row' = [row EXCEPT ![d] = "redirect"] /\ into' = [into EXCEPT ![d] = s]
    /\ from' = [from EXCEPT ![s] = @ \cup {d} \cup from[d], ![d] = {}]
    /\ UNCHANGED <<tomb, seal, claimed, closed, pending, refused, job, copy, erasing, gone, deaths>>

---------------------------------------------------------------------------
(* Manual merge.                                                            *)

(* database/conversation_merge_jobs.py admit. The worker then reads the     *)
(* sources without a transaction: Read is a step of its own.                *)
Admit ==
    /\ job = "idle" /\ \A c \in Src : row[c] = "live" /\ ~tomb[c]
    /\ job' = "admitted" /\ claimed' = [c \in Src |-> TRUE]
    /\ UNCHANGED <<row, has, into, from, tomb, seal, closed, pending, refused, copy, erasing, gone, deaths>>
Read(c) ==
    /\ job = "admitted" /\ copy[c] = {} /\ copy' = [copy EXCEPT ![c] = has[c]]
    /\ UNCHANGED <<row, has, into, from, tomb, seal, claimed, closed, pending, refused, job, erasing, gone, deaths>>

(* merge_conversations.py step 7: the merged row, listed from here on        *)
CreateTarget ==
    /\ job = "admitted" /\ \A c \in Src : copy[c] # {}
    /\ job' = "copied" /\ row' = [row EXCEPT !["m"] = "live"]
    /\ has' = [has EXCEPT !["m"] = copy["a"] \cup copy["b"]]
    /\ closed' = [closed EXCEPT !["m"] = \E c \in Src : closed[c]]
    /\ UNCHANGED <<into, from, tomb, seal, claimed, pending, refused, copy, erasing, gone, deaths>>

(* database/review_overlay_merge.py transfer: past this the merge only goes *)
(* on, before it the merge only goes back.                                  *)
CanSeal ==
    /\ row["m"] = "live" /\ ~("m" \in erasing) /\ \A c \in Src : row[c] = "live"
    /\ SealSeesDelete => \A c \in Src : ~tomb[c]
    /\ SealComparesWords => \A c \in Src : has[c] = copy[c]
Seal ==
    /\ job = "copied" /\ CanSeal
    /\ job' = "sealed" /\ seal' = [c \in Src |-> TRUE]
    /\ UNCHANGED <<row, has, into, from, tomb, claimed, closed, pending, refused, copy, erasing, gone, deaths>>

(* conversation_merge_jobs.py begin_recovery: a refused step, a failure or  *)
(* an expired lease before the seal.                                        *)
Die(j) == IF deaths < MaxDeaths THEN deaths' = deaths + 1 ELSE FALSE
GiveUp ==
    /\ job \in {"admitted", "copied"}
    /\ \/ /\ \/ job = "copied" /\ ~CanSeal
             \/ job = "admitted" /\ \E c \in Src : row[c] # "live" \/ tomb[c]
          /\ UNCHANGED deaths
       \/ Die(job)
    /\ job' = "undo"
    /\ UNCHANGED <<row, has, into, from, tomb, seal, claimed, closed, pending, refused, copy, erasing, gone>>
(* merge_conversations.py cleanup_failed_merge_target, then finish_recovery  *)
UndoTarget ==
    /\ job = "undo" /\ row["m"] # "none"
    /\ row' = [row EXCEPT !["m"] = "none"] /\ has' = [has EXCEPT !["m"] = {}]
    /\ UNCHANGED <<into, from, tomb, seal, claimed, closed, pending, refused, job, copy, erasing, gone, deaths>>
UndoClaims ==
    /\ job = "undo" /\ row["m"] = "none"
    /\ job' = "idle" /\ claimed' = [c \in Src |-> FALSE] /\ copy' = [c \in Src |-> {}]
    /\ closed' = [closed EXCEPT !["m"] = FALSE]
    /\ UNCHANGED <<row, has, into, from, tomb, seal, pending, refused, erasing, gone, deaths>>

(* database/go_conversation_purge.py delete_document(merged_into). A source  *)
(* whose merged conversation was deleted goes with it, and gets its mark in *)
(* the same commit.                                                         *)
Replace(c) ==
    /\ job = "sealed" /\ row[c] \in {"live", "hidden"}
    /\ IF tomb["m"] \/ tomb[c] \/ ~KeepRedirect
       THEN /\ row' = [row EXCEPT ![c] = "none"] /\ UNCHANGED <<into, from>>
            /\ tomb' = [tomb EXCEPT ![c] = @ \/ (MarkLeft /\ tomb["m"])]
       ELSE /\ row' = [row EXCEPT ![c] = "redirect"] /\ into' = [into EXCEPT ![c] = "m"]
            /\ from' = [from EXCEPT !["m"] = @ \cup {c} \cup from[c], ![c] = {}] /\ UNCHANGED tomb
    /\ has' = [has EXCEPT ![c] = {}]
    /\ UNCHANGED <<seal, claimed, closed, pending, refused, job, copy, erasing, gone, deaths>>
Finish ==
    /\ job = "sealed" /\ \A c \in Src : row[c] \in {"none", "redirect"}
    /\ job' = "done"
    /\ UNCHANGED <<row, has, into, from, tomb, seal, claimed, closed, pending, refused, copy, erasing, gone, deaths>>

---------------------------------------------------------------------------
Work ==
    \/ \E w \in Late : LateLands(w) \/ LateRefused(w)
    \/ \E c \in Conv : Erase(c) \/ \E d \in Conv : EraseDonor(c, d)
    \/ \E c \in Src : Read(c) \/ Replace(c)
    \/ CreateTarget \/ Seal \/ GiveUp \/ UndoTarget \/ UndoClaims \/ Finish
Person ==
    \/ \E c \in Conv : Close(c) \/ Hide(c) \/ Restore(c) \/ Delete(c)
    \/ \E s, d \in Src : Absorb(s, d)
    \/ Admit
Next == Work \/ Person
Spec == Init /\ [][Next]_vars
             /\ WF_vars(\E w \in Late : LateLands(w) \/ LateRefused(w))
             /\ WF_vars(\E c \in Conv : Erase(c) \/ \E d \in Conv : EraseDonor(c, d))
             /\ WF_vars(\E c \in Src : Read(c) \/ Replace(c)) /\ WF_vars(CreateTarget)
             /\ WF_vars(Seal) /\ WF_vars(GiveUp) /\ WF_vars(UndoTarget) /\ WF_vars(UndoClaims) /\ WF_vars(Finish)

---------------------------------------------------------------------------
Shown(c)  == row[c] = "live" /\ ~tomb[c]
Kept(c)   == row[c] \in {"live", "hidden"} /\ ~tomb[c]     \* hidden ones are in the Discarded list and can be restored
Quiet     == job \in {"idle", "done"} /\ erasing = {}
Known     == Word \ (pending \cup refused)

TypeOK == /\ has \in [Conv -> SUBSET Word] /\ row \in [Conv -> {"none", "live", "hidden", "redirect"}]
          /\ gone \subseteq Word /\ pending \subseteq Late /\ deaths \in 0..MaxDeaths

(* Promise 2 *)
NeverLost  == \A w \in Known \ gone : \E c \in Conv : Kept(c) /\ w \in has[c]
NeverTwice == Quiet => \A w \in Known : Cardinality({c \in Conv : Kept(c) /\ w \in has[c]}) <= 1
(* Promise 3 *)
StaysDeleted == Quiet => \A c \in Conv : Kept(c) => has[c] \cap gone = {}
(* The cascade also reaches the rows that led to it, whose audio goes then. *)
NothingLeft == Quiet => \A c \in Conv : row[c] = "redirect" => ~Marked(c)
(* Late words of a deleted conversation do not start a new one ...         *)
NoEcho == [][\A w \in Late : (w \in pending /\ w \in has'[New(w)]) => First(w) \notin gone]_vars
(* ... and only those are answered with "deleted" (promise 2).             *)
RefusedRightly == \A w \in refused : First(w) \in gone
(* Promise 4 *)
MergeEnds == (job \in {"admitted", "copied", "sealed", "undo"}) ~> (job \in {"idle", "done"})
LateEnds  == <>[](pending = {})
EraseEnds == []<>(erasing = {})
=============================================================================
