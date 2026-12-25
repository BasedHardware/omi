------------------------------- MODULE Views -------------------------------
(* What the list, the detail page, search and a shared link show of one     *)
(* conversation. The list and the detail page read the stored row, so they  *)
(* are the row here. Search and the share hint are copies made after it.    *)
(* Paths are relative to backend/.                                          *)
EXTENDS Naturals, FiniteSets

CONSTANTS
    MaxEdit, MaxFail,
    \* The code as it is: ReadAgain is FALSE, the other three are TRUE.
    ReadAgain,       \* an index write looks at the row again and repeats if it changed
    SearchHydrates,  \* a search result is read from its row before it is shown
    LinkChecksRow,   \* a shared link is refused unless its row allows it
    LinkFindsOwner   \* a shared link without a hint asks the database
Writer == {"x", "y"}
VARIABLES
    doc,     \* [v, up, shared]: the title's version, not deleted, shared
    index,   \* 0 for no entry, else the version of the title it holds
    hint,    \* redis memories-visibility:{id}
    sync,    \* index writes under way: [st, saw], saw 0 for a deleted row
    ask,     \* visibility requests that wrote the row and not yet the hint
    fails
vars == <<doc, index, hint, sync, ask, fails>>
Off == [st |-> "off", saw |-> 0]
Now == IF doc.up THEN doc.v ELSE 0

Init == /\ doc = [v |-> 1, up |-> TRUE, shared |-> FALSE] /\ index = 1 /\ hint = FALSE
        /\ sync = [w \in Writer |-> Off] /\ ask = {} /\ fails = 0

(* Each stored write is followed by its own index write, on its own worker: *)
(* database/conversations.py _sync_conversation_search_index.               *)
Store(w, d) == /\ sync[w].st = "off" /\ doc' = d /\ sync' = [sync EXCEPT ![w] = [st |-> "read", saw |-> 0]]
               /\ UNCHANGED <<index, hint, ask, fails>>
Edit(w)   == doc.up /\ doc.v <= MaxEdit /\ Store(w, [doc EXCEPT !.v = @ + 1])
Delete(w) == doc.up /\ Store(w, [doc EXCEPT !.up = FALSE])

(* utils/conversations/typesense_index.py _sync_conversation_index_after_write *)
Look(w) == /\ sync[w].st = "read" /\ sync' = [sync EXCEPT ![w] = [st |-> "put", saw |-> Now]]
           /\ UNCHANGED <<doc, index, hint, ask, fails>>
Put(w)  == /\ sync[w].st = "put" /\ index' = sync[w].saw
           /\ sync' = [sync EXCEPT ![w] = IF ReadAgain THEN [@ EXCEPT !.st = "check"] ELSE Off]
           /\ UNCHANGED <<doc, hint, ask, fails>>
Check(w) == /\ sync[w].st = "check"
            /\ sync' = [sync EXCEPT ![w] = IF Now = @.saw THEN Off ELSE [st |-> "put", saw |-> Now]]
            /\ UNCHANGED <<doc, index, hint, ask, fails>>
(* Search is fail-open: a refused or lost index write is not repeated.      *)
Lose(w) == /\ sync[w].st # "off" /\ fails < MaxFail /\ fails' = fails + 1 /\ sync' = [sync EXCEPT ![w] = Off]
           /\ UNCHANGED <<doc, index, hint, ask>>

(* routers/conversations.py set_conversation_visibility: row first, then hint*)
Share(on) == /\ doc.up /\ doc.shared # on /\ Cardinality(ask) < 2 /\ doc' = [doc EXCEPT !.shared = on]
             /\ ask' = ask \cup {on} /\ UNCHANGED <<index, hint, sync, fails>>
Hint(on)  == /\ on \in ask /\ ask' = ask \ {on}
             /\ \/ hint' = on /\ UNCHANGED fails
                \/ fails < MaxFail /\ fails' = fails + 1 /\ UNCHANGED hint
             /\ UNCHANGED <<doc, index, sync>>
Expire    == hint /\ hint' = FALSE /\ UNCHANGED <<doc, index, sync, ask, fails>>

Step(w) == Look(w) \/ Put(w) \/ Check(w)
Next == \/ \E w \in Writer : Edit(w) \/ Delete(w) \/ Step(w) \/ Lose(w)
        \/ \E on \in BOOLEAN : Share(on) \/ Hint(on)
        \/ Expire
Spec == Init /\ [][Next]_vars /\ \A w \in Writer : WF_vars(Step(w))

Settled == \A w \in Writer : sync[w].st = "off"
(* routers/conversations.py get_shared_conversation_by_id; redis_db.py        *)
LinkOpens == (hint \/ LinkFindsOwner) /\ (LinkChecksRow => doc.up /\ doc.shared)
(* Promises 3 and 6 *)
LinkAgrees     == LinkOpens <=> (doc.up /\ doc.shared)
NoDeletedFound == (~doc.up /\ index # 0) => SearchHydrates
SearchAgrees   == Settled => index = Now
=============================================================================
