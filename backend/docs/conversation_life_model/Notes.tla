------------------------------- MODULE Notes -------------------------------
(* The notes, the title and one task of a conversation, while late words    *)
(* arrive, notes fail or are made again, the person edits, finishes and     *)
(* deletes, and a manual merge moves everything to a new conversation.      *)
(* Words.tla covers where the words are; here a merge always seals.         *)
(* Paths are relative to backend/.                                          *)
EXTENDS Naturals, FiniteSets

CONSTANTS
    MaxRev,          \* how often late words reach the conversation, plus one
    MaxAgain,        \* how often the person asks for the notes again
    MaxDeaths,       \* workers that die between two commits
    \* The code as it is has all of these TRUE. FALSE puts one old fault back.
    CarryEdits,      \* a merge keeps the typed title of its source
    MoveTasks,       \* a merge moves the tasks; it used to delete and extract again
    PersonsStay,     \* a rewrite leaves finished and edited tasks alone
    EnrollFirst,     \* the first notes enter their task in the receipt
    Reread,          \* a rewrite looks at the tasks again when it deletes them
    CheckMark,       \* the task commit refuses a deleted conversation
    MergeOwes,       \* a merge whose notes failed owes them
    \* Deliberate faults that the code never had.
    TitleReread,     \* the notes commit reads the typed title, not the worker's old copy
    RevisionFence    \* the notes commit refuses words it did not see
None == "-"
Conv == {"c", "m"}                 \* m is the merged conversation
Id   == 1..4                       \* document ids of the task

VARIABLES
    row,     \* none, live, redirect
    tomb,    \* the owner deleted it
    rev,     \* sync_content_revision: 0 is a conversation without speech
    notes,   \* the revision the notes describe, 0 for none
    owed,    \* summary_due_at is set
    title,   \* minimum, notes, typed
    typed,   \* user_title is set
    task,    \* id -> [on, st]: st is none, open, done or edited
    led,     \* action_item_refresh: ids entered for this task, per conversation
    wish,    \* what the person last did with the task
    did,     \* the person has typed a title
    run,     \* the notes worker: [st, on, rev, typed, kind, old]
    merge,   \* idle, sealed, moved, done
    again, deaths
vars == <<row, tomb, rev, notes, owed, title, typed, task, led, wish, did, run, merge, again, deaths>>

Idle == [st |-> "idle", on |-> "c", rev |-> 0, typed |-> FALSE, kind |-> None, old |-> {}]
Init ==
    /\ row = [x \in Conv |-> IF x = "c" THEN "live" ELSE "none"] /\ tomb = [x \in Conv |-> FALSE]
    /\ rev = [x \in Conv |-> IF x = "c" THEN 1 ELSE 0] /\ notes = [x \in Conv |-> 0]
    /\ owed = [x \in Conv |-> x = "c"] /\ title = [x \in Conv |-> "minimum"] /\ typed = [x \in Conv |-> FALSE]
    /\ task = [i \in Id |-> [on |-> None, st |-> "none"]] /\ led = [x \in Conv |-> {}]
    /\ wish = None /\ did = FALSE /\ run = Idle /\ merge = "idle" /\ again = 0 /\ deaths = 0

On(x)  == {i \in Id : task[i].on = x}
Free   == {i \in Id : task[i].on = None /\ i \notin led["c"] \cup led["m"] /\ i \notin run.old}
New    == CHOOSE i \in Free : TRUE
Persons(i) == task[i].st \in {"done", "edited"}
Gone(i) == [task EXCEPT ![i] = [on |-> None, st |-> "none"]]
Live(x) == row[x] = "live" /\ ~tomb[x]

---------------------------------------------------------------------------
(* Late words: utils/sync/assignment.py. They owe new notes (rearm_on_revision_change). *)
Words(x) ==
    /\ Live(x) /\ rev[x] < MaxRev /\ ~(x = "c" /\ merge # "idle")
    /\ rev' = [rev EXCEPT ![x] = @ + 1] /\ owed' = [owed EXCEPT ![x] = TRUE]
    /\ UNCHANGED <<row, tomb, notes, title, typed, task, led, wish, did, run, merge, again, deaths>>

(* The notes writer. One run at a time holds the processing lease:          *)
(* utils/conversations/lifecycle.py processing_admission_guard, utils/enrichment/consumer.py.      *)
(* "first" and "refresh" pay a debt; "again" is asked for by the person.    *)
Begin(x) ==
    /\ run.st = "idle" /\ Live(x) /\ ~(x = "c" /\ merge # "idle")
    /\ \/ owed[x] /\ UNCHANGED again
          /\ run' = [Idle EXCEPT !.st = "think", !.on = x, !.rev = rev[x], !.typed = typed[x],
                                 !.kind = IF notes[x] = 0 THEN "first" ELSE "refresh"]
       \/ notes[x] > 0 /\ again < MaxAgain /\ again' = again + 1
          /\ run' = [Idle EXCEPT !.st = "think", !.on = x, !.rev = rev[x], !.typed = typed[x], !.kind = "again"]
    /\ UNCHANGED <<row, tomb, rev, notes, owed, title, typed, task, led, wish, did, merge, deaths>>

(* database/conversations.py persist_processing_result_with_lifecycle reads the*)
(* mark, the revision and user_title.                                       *)
Persist ==
    LET x == run.on  keep == IF TitleReread THEN typed[x] ELSE run.typed IN
    /\ run.st = "think"
    /\ IF Live(x) /\ (RevisionFence => rev[x] = run.rev)
       THEN /\ notes' = [notes EXCEPT ![x] = run.rev] /\ owed' = [owed EXCEPT ![x] = FALSE]
            /\ title' = [title EXCEPT ![x] = IF keep THEN "typed" ELSE "notes"]
            /\ run' = [run EXCEPT !.st = "tasks"]
       ELSE run' = Idle /\ UNCHANGED <<notes, owed, title>>
    /\ UNCHANGED <<row, tomb, rev, typed, task, led, wish, did, merge, again, deaths>>

(* The model call failed: the debt stays (summary_delivery.py).             *)
Fail == /\ run.st = "think" /\ deaths < MaxDeaths /\ deaths' = deaths + 1 /\ run' = Idle
        /\ UNCHANGED <<row, tomb, rev, notes, owed, title, typed, task, led, wish, did, merge, again>>

(* Tasks after late words: one transaction, database/action_item_refresh.py *)
(* reconcile. It adds what the receipt and the rows do not know.            *)
Marked(x) == CheckMark /\ tomb[x]
Refresh ==
    LET x == run.on IN
    /\ run.st = "tasks" /\ run.kind = "refresh" /\ (On(x) # {} \/ led[x] # {}) /\ run' = Idle
    /\ IF row[x] = "live" /\ ~Marked(x)
       THEN IF led[x] \cup On(x) # {} THEN led' = [led EXCEPT ![x] = @ \cup On(x)] /\ UNCHANGED task
                                       ELSE UNCHANGED <<led, task>>
       ELSE UNCHANGED <<led, task>>
    /\ UNCHANGED <<row, tomb, rev, notes, owed, title, typed, wish, did, merge, again, deaths>>

(* First notes, notes asked for again, and a refresh that knows no tasks:   *)
(* utils/conversations/process_conversation.py _write_action_items lists,   *)
(* deletes and creates in three steps.                                      *)
List ==
    LET x == run.on IN
    /\ run.st = "tasks" /\ ~(run.kind = "refresh" /\ (On(x) # {} \/ led[x] # {}))
    /\ IF (PersonsStay /\ \E i \in On(x) : task[i].st = "done")
       THEN run' = Idle                            \* the finished row already says it: not_yet_listed
       ELSE run' = [run EXCEPT !.st = "delete", !.old = {i \in On(x) : PersonsStay => ~Persons(i)}]
    /\ UNCHANGED <<row, tomb, rev, notes, owed, title, typed, task, led, wish, did, merge, again, deaths>>
(* action_item_refresh.py begin_replacement                                 *)
Remove ==
    LET x == run.on
        taken == IF Reread THEN {i \in run.old : task[i].on = None \/ (PersonsStay /\ Persons(i))} ELSE {}
        cut   == run.old \ taken
        left  == led[x] \ cut IN
    /\ run.st = "delete"
    /\ task' = [i \in Id |-> IF i \in cut THEN [on |-> None, st |-> "none"] ELSE task[i]]
    /\ led' = [led EXCEPT ![x] = left]
    /\ run' = IF left \cup taken # {} THEN Idle ELSE [run EXCEPT !.st = "create"]
    /\ UNCHANGED <<row, tomb, rev, notes, owed, title, typed, wish, did, merge, again, deaths>>
(* database/action_items.py create_documents                                *)
Create ==
    LET x == run.on IN
    /\ run.st = "create" /\ run' = Idle
    /\ IF Marked(x) THEN UNCHANGED <<task, led>>
       ELSE /\ Free # {} /\ task' = [task EXCEPT ![New] = [on |-> x, st |-> "open"]]
            /\ led' = IF EnrollFirst /\ row[x] = "live" THEN [led EXCEPT ![x] = @ \cup {New}] ELSE led
    /\ UNCHANGED <<row, tomb, rev, notes, owed, title, typed, wish, did, merge, again, deaths>>

---------------------------------------------------------------------------
(* The person.                                                              *)
Title(x) == /\ Live(x) /\ typed' = [typed EXCEPT ![x] = TRUE] /\ title' = [title EXCEPT ![x] = "typed"] /\ did' = TRUE
            /\ ~did
            /\ UNCHANGED <<row, tomb, rev, notes, owed, task, led, wish, run, merge, again, deaths>>
Task(i, s) ==
    /\ task[i].st = "open" /\ wish = None /\ wish' = s
    /\ task' = IF s = "deleted" THEN Gone(i) ELSE [task EXCEPT ![i].st = s]
    /\ UNCHANGED <<row, tomb, rev, notes, owed, title, typed, led, did, run, merge, again, deaths>>
(* routers/conversations.py _delete_conversation_under_gate: the mark, then the tasks, then the row *)
Delete(x) ==
    /\ Live(x) /\ ~(x = "c" /\ merge \in {"sealed", "moved"}) /\ tomb' = [tomb EXCEPT ![x] = TRUE]
    /\ UNCHANGED <<row, rev, notes, owed, title, typed, task, led, wish, did, run, merge, again, deaths>>
Erase(x) ==
    /\ tomb[x] /\ row[x] = "live" /\ row' = [row EXCEPT ![x] = "none"]
    /\ task' = [i \in Id |-> IF task[i].on = x THEN [on |-> None, st |-> "none"] ELSE task[i]]
    /\ UNCHANGED <<tomb, rev, notes, owed, title, typed, led, wish, did, run, merge, again, deaths>>

---------------------------------------------------------------------------
(* The manual merge, from its seal on (database/review_overlay_merge.py).   *)
(* Its own notes are written before the seal and may fail.                  *)
Merge ==
    LET had == notes["c"] > 0 IN
    /\ merge = "idle" /\ Live("c") /\ run.st = "idle" /\ merge' = "sealed"
    /\ row' = [row EXCEPT !["m"] = "live"] /\ rev' = [rev EXCEPT !["m"] = rev["c"]]
    /\ \E ok \in BOOLEAN :
          /\ (~ok => deaths < MaxDeaths) /\ deaths' = IF ok THEN deaths ELSE deaths + 1
          /\ notes' = [notes EXCEPT !["m"] = IF ok THEN rev["c"] ELSE 0]
          /\ title' = [title EXCEPT !["m"] = IF ok THEN "notes" ELSE "minimum"]
          /\ owed'  = [owed EXCEPT !["m"] = ~ok /\ MergeOwes]
          /\ LET make == ok /\ (~had \/ ~MoveTasks) IN      \* _tasks_were_extracted
             /\ task' = IF make THEN [task EXCEPT ![New] = [on |-> "m", st |-> "open"]] ELSE task
             /\ led' = [led EXCEPT !["m"] = led["c"] \cup (IF make /\ EnrollFirst THEN {New} ELSE {})]
    /\ UNCHANGED <<tomb, typed, wish, did, run, again>>
(* utils/conversations/merge_conversations.py _move_tasks. If m was deleted, they go with it. *)
Move ==
    /\ merge = "sealed" /\ merge' = "moved"
    /\ task' = [i \in Id |-> IF task[i].on # "c" THEN task[i]
                              ELSE IF MoveTasks /\ ~tomb["m"] THEN [task[i] EXCEPT !.on = "m"]
                              ELSE [on |-> None, st |-> "none"]]
    /\ UNCHANGED <<row, tomb, rev, notes, owed, title, typed, led, wish, did, run, again, deaths>>
(* database/go_conversation_purge.py delete_document and _carried_edits     *)
Replace ==
    /\ merge = "moved" /\ merge' = "done"
    /\ IF Live("m")
       THEN /\ row' = [row EXCEPT !["c"] = "redirect"]
            /\ IF CarryEdits /\ typed["c"]
               THEN typed' = [typed EXCEPT !["m"] = TRUE] /\ title' = [title EXCEPT !["m"] = "typed"]
               ELSE UNCHANGED <<typed, title>>
       ELSE row' = [row EXCEPT !["c"] = "none"] /\ UNCHANGED <<typed, title>>
    /\ UNCHANGED <<tomb, rev, notes, owed, task, led, wish, did, run, again, deaths>>

---------------------------------------------------------------------------
Writer == Persist \/ Refresh \/ List \/ Remove \/ Create
Next ==
    \/ \E x \in Conv : Words(x) \/ Begin(x) \/ Title(x) \/ Delete(x) \/ Erase(x)
    \/ \E i \in Id, s \in {"done", "edited", "deleted"} : Task(i, s)
    \/ Writer \/ Fail \/ Merge \/ Move \/ Replace
Spec == Init /\ [][Next]_vars /\ WF_vars(Writer) /\ WF_vars(\E x \in Conv : Begin(x))
             /\ WF_vars(Move) /\ WF_vars(Replace) /\ WF_vars(\E x \in Conv : Erase(x))

---------------------------------------------------------------------------
Settled == run.st = "idle" /\ merge \in {"idle", "done"} /\ \A x \in Conv : ~(tomb[x] /\ row[x] = "live")
Rows    == {i \in Id : task[i].on # None}
TypeOK  == Free # {} /\ \A x \in Conv : notes[x] <= rev[x]
(* Promise 1 *)
TitleKept == (did /\ Settled) => \A x \in Conv : Live(x) => title[x] = "typed"
TaskKept  == (wish \in {"done", "edited"} /\ Settled /\ \E x \in Conv : Live(x)) => \E i \in Rows : task[i].st = wish
(* Promise 3 *)
NothingAfterDelete == (Settled /\ \A x \in Conv : ~Live(x)) => Rows = {}
(* Promise 4 *)
NotesOrDebt == \A x \in Conv : (Live(x) /\ notes[x] < rev[x]) => owed[x]
NotesCome   == \A x \in Conv : (row[x] = "live" /\ owed[x]) ~> (~owed[x] \/ row[x] # "live")
MergeEnds   == (merge = "sealed") ~> (merge = "done")
(* Promise 5 *)
OnceOnly   == Settled => Cardinality(Rows) <= 1
StaysAsLeft == (wish # None /\ Settled) => \A i \in Rows : task[i].st = wish
=============================================================================
