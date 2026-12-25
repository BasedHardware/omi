------------------------------- MODULE Cards -------------------------------
(* Automatic grouping: one live recording is shown as cards, which the      *)
(* builder splits, joins and extends while speech arrives, and which the    *)
(* person edits and deletes. The words stay on the recording, so a card can *)
(* be made again; what matters is that every line has one card and that a   *)
(* deleted line has none. Paths are relative to backend/.                   *)
EXTENDS Naturals, FiniteSets

CONSTANTS
    Lines,           \* lines of speech in the recording
    \* The code as it is has all of these TRUE. FALSE puts a deliberate fault in.
    RowFence,        \* the commit refuses rows that changed since they were read
    MarkFence,       \* the commit refuses to touch a deleted card
    SpansStay,       \* a delete records its lines on the recording
    KeepEdited       \* the plan never dissolves a card the person edited
Line == 1..Lines
Card == {"p", "q", "r"}
Pass == {"one", "two"}
None == "-"

VARIABLES
    heard,    \* lines that arrived
    claim,    \* line -> the card that shows it
    card,     \* card -> none, open, done
    edited,   \* card -> user_title and the like
    tomb,     \* card -> deleted
    erasing,  \* deleted cards whose rows are still there
    cut,      \* deleted_spans
    late,     \* v3_pending: speech without a pass
    pass      \* builder -> what it loaded; moved: a card or claim changed since (update_time)
vars == <<heard, claim, card, edited, tomb, erasing, cut, late, pass>>

Off == [st |-> "off", heard |-> 0, claim |-> [l \in Line |-> None], card |-> [c \in Card |-> "none"],
        keep |-> {}, cut |-> {}, moved |-> FALSE]
Init ==
    /\ heard = 0 /\ claim = [l \in Line |-> None] /\ card = [c \in Card |-> "none"]
    /\ edited = [c \in Card |-> FALSE] /\ tomb = [c \in Card |-> FALSE] /\ erasing = {} /\ cut = {}
    /\ late = FALSE /\ pass = [b \in Pass |-> Off]
On(c) == {l \in Line : claim[l] = c}
Moved == [b \in Pass |-> IF pass[b].st = "off" THEN Off ELSE [pass[b] EXCEPT !.moved = TRUE]]

(* Speech arrives: the recording only grows.                                *)
Speak == /\ heard < Lines /\ heard' = heard + 1 /\ late' = TRUE
         /\ UNCHANGED <<claim, card, edited, tomb, erasing, cut, pass>>

(* utils/conversations/v3/service.py loads outside a transaction. Builders   *)
(* hold a lease; the promises hold even when two of them always overlap.    *)
Load(b) ==
    /\ pass[b].st = "off" /\ late
    /\ pass' = [pass EXCEPT ![b] = [st |-> "plan", heard |-> heard, claim |-> claim, card |-> card,
                                    keep |-> {c \in Card : KeepEdited /\ edited[c]}, cut |-> cut, moved |-> FALSE]]
    /\ UNCHANGED <<heard, claim, card, edited, tomb, erasing, cut, late>>

(* Any grouping that keeps finished and edited cards whole and follows the  *)
(* order of the lines: utils/conversations/v3/planner.py keep published,    *)
(* refinement.py _eligible, outline.py skips deleted_spans.             *)
Fits(b, g) ==
    LET s == pass[b] IN
    /\ \A l \in Line : (g[l] = None) <=> (l > s.heard \/ l \in s.cut)
    /\ \A l \in Line : (s.claim[l] # None /\ l \notin s.cut /\ (s.card[s.claim[l]] = "done" \/ s.claim[l] \in s.keep))
                          => g[l] = s.claim[l]
    /\ \A l \in Line : (g[l] # None /\ s.card[g[l]] = "done") => s.claim[l] = g[l]
    /\ \A k, l, m \in Line : (k < l /\ l < m /\ g[k] = g[m] /\ g[k] # None) => g[l] \in {None, g[k]}

(* database/conversations_v3.py commit_projection                      *)
Commit(b) ==
    LET s == pass[b] IN
    /\ s.st = "plan"
    /\ \/ /\ RowFence => ~s.moved
          /\ \E g \in [Line -> Card \cup {None}] :
                LET touched == {c \in Card : \E l \in Line : (g[l] = c) # (s.claim[l] = c)}
                    after(c) == {l \in Line : g[l] = c} IN
                /\ Fits(b, g) /\ (MarkFence => \A c \in touched : ~tomb[c])
                /\ \A c \in touched : s.card[c] = "none" => card[c] = "none" /\ ~tomb[c]    \* target_exists
                /\ claim' = [l \in Line |-> IF l > s.heard THEN claim[l] ELSE g[l]]
                /\ \E shut \in SUBSET Card :
                      card' = [c \in Card |-> IF c \notin touched THEN card[c]
                                              ELSE IF after(c) = {} THEN "none" ELSE IF c \in shut THEN "done" ELSE "open"]
          /\ late' = (heard > s.heard)
          /\ pass' = [Moved EXCEPT ![b] = Off] /\ UNCHANGED edited
       \* A refused commit leaves v3_pending set, so another pass follows.
       \/ /\ (RowFence /\ s.moved) \/ (MarkFence /\ \E c \in Card : tomb[c] /\ c \in erasing)
          /\ pass' = [pass EXCEPT ![b] = Off] /\ UNCHANGED <<claim, card, edited, late>>
    /\ UNCHANGED <<heard, tomb, erasing, cut>>

(* The person                                                               *)
Edit(c) == /\ card[c] # "none" /\ ~tomb[c] /\ ~edited[c] /\ edited' = [edited EXCEPT ![c] = TRUE] /\ pass' = Moved
           /\ UNCHANGED <<heard, claim, card, tomb, erasing, cut, late>>
Delete(c) == /\ card[c] # "none" /\ ~tomb[c] /\ tomb' = [tomb EXCEPT ![c] = TRUE] /\ erasing' = erasing \cup {c}
             /\ UNCHANGED <<heard, claim, card, edited, cut, late, pass>>
(* database/conversations_v3.py release_claims, then the row           *)
Release(c) == /\ c \in erasing /\ On(c) # {} /\ claim' = [l \in Line |-> IF claim[l] = c THEN None ELSE claim[l]]
              /\ cut' = (IF SpansStay THEN cut \cup On(c) ELSE cut) /\ pass' = Moved
              /\ UNCHANGED <<heard, card, edited, tomb, erasing, late>>
Remove(c) == /\ c \in erasing /\ On(c) = {} /\ card' = [card EXCEPT ![c] = "none"] /\ erasing' = erasing \ {c} /\ pass' = Moved
             /\ UNCHANGED <<heard, claim, edited, tomb, cut, late>>

Next == \/ Speak \/ \E b \in Pass : Load(b) \/ Commit(b)
        \/ \E c \in Card : Edit(c) \/ Delete(c) \/ Release(c) \/ Remove(c)
Spec == Init /\ [][Next]_vars

Settled == ~late /\ erasing = {} /\ \A b \in Pass : pass[b].st = "off"
(* Promises 1, 2 and 3. A line can only be in one card, because claim is a function. *)
EveryLineShown == Settled => \A l \in 1..heard : l \in cut \/ (claim[l] # None /\ card[claim[l]] # "none" /\ ~tomb[claim[l]])
DeletedStay    == [][\A l \in Line : (claim[l] # None /\ tomb[claim[l]]) => claim'[l] \in {claim[l], None}]_vars
CutStays       == \A l \in cut : claim[l] = None
DeletedCut     == [][\A l \in Line : (claim[l] = None /\ l \in cut) => claim'[l] = None]_vars
NoGhost        == [][\A l \in Line : (claim[l] # None /\ tomb[claim[l]] /\ claim'[l] = None) => l \in cut']_vars
EditedStay     == \A c \in Card : (edited[c] /\ ~tomb[c]) => card[c] # "none" /\ On(c) # {}
=============================================================================
