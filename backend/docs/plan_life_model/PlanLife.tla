------------------------------ MODULE PlanLife ------------------------------
(* What one person pays and what they get: Stripe, Google Play, a prepaid
   grant, two accounts, and every service that reads the plan.

   Time is a few slots; a month is one slot and a year is two. An action is one
   write that another process can see, so a worker can die between any two of
   them. Paths are relative to the repository root. README.md has the results,
   the assumptions and what is left out. *)
EXTENDS Naturals, FiniteSets, Sequences

CONSTANTS
  Subs, Tokens,    \* Stripe subscriptions and Google purchase tokens that may be bought
  Hooks, Plays,    \* Stripe webhook workers, Google Play workers
  Users,           \* "a" pays; "b" is a second account on the same phone
  Prepaid,         \* TRUE: "a" can redeem a prepaid grant
  T,               \* the last slot
  MaxDeaths, MaxRepeats, MaxPays,
  RenewInWrite,    \* TRUE: a renewal may fall between one webhook's read and its write
  BothSheets,      \* TRUE: a card page and Google's sheet may be open at once
  Lossy,           \* TRUE: a webhook or notification may never arrive
  \* The fixes on this branch. FALSE is the code before them.
  FixReplace, FixFirstBuy, FixGoGrant,
  \* Guards the code already has (or an open change adds). FALSE is a deliberate fault.
  StaleGuard,      \* a paid event is compared with what Stripe says now
  BindingGuard,    \* a write is refused when the row changed since it was read
  KeepNewer,       \* the end of an old subscription never removes a newer one
  CheckoutGuard,   \* checkout looks for a finished payment that has no webhook yet
  StopUnpaid,      \* a cancel also stops collecting unpaid invoices (#30355)
  LateBuyStops,    \* a payment that lands after deletion is cancelled
  DeletePlay,      \* deleting the account cancels Google Play too
  OwnerCheck,      \* a purchase serves only the account that bought it
  NONE

VARIABLES
  now,
  sub,      \* Stripe: s -> [st, end, cap, iv, next, asked]
  tok,      \* Google: p -> [st, end, ack, link, by]
  cover,    \* slot -> how many times it is paid for (refunds are taken off)
  after,    \* a charge was made after a confirmed cancel
  ev,       \* Stripe events in flight: snapshots
  note,     \* Google notifications in flight: tokens
  row,      \* users/{uid}.subscription: u -> [src, end]
  linked,   \* users/a has a stripe_customer_id
  intent,   \* users/a has the checkout's own customer
  ptr,      \* the current Google token: u -> token
  owner,    \* the account a token is bound to
  grant,    \* the end of users/a.subscription_promo, 0 when there is none
  hook,     \* per webhook worker: the event and what it read
  play,     \* per Google Play worker: the same, and its next step
  app,      \* what the app of "a" shows
  seen,     \* the app has opened since something last changed outside
  acct,     \* "open", "closing", "closed"
  pays, repeats, deaths

vars == <<now, sub, tok, cover, after, ev, note, row, linked, intent, ptr, owner, grant,
          hook, play, app, seen, acct, pays, repeats, deaths>>
stripeV == <<sub, ev>>
googleV == <<tok, note>>
moneyV  == <<cover, after, pays>>
rowV    == <<row, linked, ptr, owner, grant>>
workV   == <<hook, play>>
countV  == <<repeats, deaths>>

Slots  == 0..(T + 1)
Months == [month |-> 1, year |-> 2]
NoRow  == [src |-> NONE, end |-> 0]
Idle   == [on |-> NONE]
Min(x, y) == IF x < y THEN x ELSE y

Init ==
  /\ now = 0
  /\ sub = [s \in Subs |-> [st |-> "none", end |-> 0, cap |-> FALSE, iv |-> "month", next |-> "month", asked |-> FALSE]]
  /\ tok = [p \in Tokens |-> [st |-> "none", end |-> 0, ack |-> FALSE, link |-> NONE, by |-> NONE]]
  /\ cover = [t \in Slots |-> 0] /\ after = FALSE /\ ev = {} /\ note = {}
  /\ row = [u \in Users |-> NoRow] /\ linked = FALSE /\ intent = FALSE
  /\ ptr = [u \in Users |-> NONE] /\ owner = [p \in Tokens |-> NONE] /\ grant = 0
  /\ hook = [h \in Hooks |-> Idle] /\ play = [w \in Plays |-> Idle] /\ app = "free" /\ seen = TRUE /\ acct = "open"
  /\ pays = 0 /\ repeats = 0 /\ deaths = 0

-----------------------------------------------------------------------------
NoHook == \A h \in Hooks : hook[h] = Idle
NoPlay == \A w \in Plays : play[w] = Idle
Running(s) == sub[s].st \in {"trial", "active"}          \* Stripe's active and trialing
Alive(s)   == sub[s].st \in {"trial", "active", "due"}   \* can still charge
OnGoogle(p) == tok[p].st \in {"on", "off"} /\ tok[p].end > now
RowLive(u) == row[u].src # NONE /\ row[u].end > now
PlayRow(u) == RowLive(u) /\ row[u].src \in Tokens
Granted    == grant > now
Paid(from, n, by) == [t \in Slots |-> IF t >= from /\ t < from + n THEN cover[t] + by ELSE cover[t]]
Unpay(end) == [t \in Slots |-> IF t >= now /\ t < end /\ cover[t] > 0 THEN cover[t] - 1 ELSE cover[t]]
Snap(s, r) == [s |-> s, st |-> r.st, end |-> r.end]
Sorted(S)  == CHOOSE x \in S : TRUE

-----------------------------------------------------------------------------
(* STRIPE *)

(* Admission: backend/routers/payment.py:1097; backend/utils/subscription.py:1036
   (needs a stored customer); backend/utils/checkout_guard.py (does not);
   backend/utils/subscription.py play_admission_refusal. *)
Admitted ==
  /\ acct = "open" /\ ~RowLive("a") /\ ~\E p \in Tokens : tok[p].by = "a" /\ tok[p].st \in {"on", "off", "hold"}
  /\ (linked \/ CheckoutGuard) => ~\E s \in Subs : Alive(s)

Checkout(s, iv, st) ==
  /\ sub[s].st = "none" /\ pays < MaxPays
  /\ \/ Admitted
     \/ acct # "open" /\ ~\E x \in Subs : Alive(x)       \* the payment page was already open
  /\ LET r == [st |-> st, end |-> now + (IF st = "trial" THEN 1 ELSE Months[iv]), cap |-> FALSE,
               iv |-> iv, next |-> iv, asked |-> FALSE]
     IN /\ sub' = [sub EXCEPT ![s] = r] /\ ev' = ev \cup {Snap(s, r)}
        /\ cover' = IF st = "trial" THEN cover ELSE Paid(now, Months[iv], 1)
  /\ intent' = (intent \/ CheckoutGuard) /\ pays' = pays + 1 /\ seen' = FALSE
  /\ UNCHANGED <<now, googleV, after, rowV, workV, app, acct, countV>>

StripeMoves(s, r, money, late) ==
  /\ sub' = [sub EXCEPT ![s] = r] /\ ev' = ev \cup {Snap(s, r)}
  /\ cover' = money /\ after' = (after \/ late) /\ seen' = FALSE
  /\ UNCHANGED <<now, googleV, pays, rowV, intent, workV, app, acct, countV>>

Boundary(s) ==                                           \* the period ends; Stripe acts at once
  /\ Running(s) /\ sub[s].end = now /\ (NoHook \/ RenewInWrite)
  /\ IF sub[s].cap THEN StripeMoves(s, [sub[s] EXCEPT !.st = "ended"], cover, FALSE)
     ELSE LET iv == sub[s].next
              r  == [sub[s] EXCEPT !.end = now + Months[iv], !.iv = iv]
          IN \/ StripeMoves(s, [r EXCEPT !.st = "active"], Paid(now, Months[iv], 1), sub[s].asked)
             \/ StripeMoves(s, [r EXCEPT !.st = "due"], cover, FALSE)

Retry(s) ==                                              \* the failed card is tried again
  /\ sub[s].st = "due"
  /\ \/ StripeMoves(s, [sub[s] EXCEPT !.st = "active"], Paid(now, sub[s].end - now, 1), sub[s].asked)
     \/ StripeMoves(s, [sub[s] EXCEPT !.st = "ended", !.end = now], cover, FALSE)

(* backend/routers/payment.py:1677. The search is by account, so it needs no
   stored row. Yearly to monthly is a schedule: payment.py:1312. *)
CancelRoute(s) == ~PlayRow("a")      \* then both the cancel and the portal answer with Google's page
Cancel(s) ==
  /\ Alive(s) /\ ~sub[s].cap /\ CancelRoute(s) /\ acct = "open"
  /\ LET r == [sub[s] EXCEPT !.cap = TRUE, !.asked = TRUE]
     IN StripeMoves(s, IF sub[s].st = "due" /\ StopUnpaid THEN [r EXCEPT !.st = "ended", !.end = now] ELSE r, cover, FALSE)
Resume(s) ==
  /\ Running(s) /\ sub[s].cap /\ sub[s].end > now /\ acct = "open"
  /\ StripeMoves(s, [sub[s] EXCEPT !.cap = FALSE, !.asked = FALSE], cover, FALSE)
ChangeInterval(s) ==
  /\ Running(s) /\ ~sub[s].cap /\ acct = "open" /\ sub[s].end > now
  /\ \/ sub[s].iv = "year" /\ sub[s].next = "year" /\ StripeMoves(s, [sub[s] EXCEPT !.next = "month"], cover, FALSE)
     \/ sub[s].iv = "month" /\ sub[s].st = "active"      \* starts now; the unused month is credited
        /\ StripeMoves(s, [sub[s] EXCEPT !.iv = "year", !.next = "year", !.end = now + 2],
                       [t \in Slots |-> IF t >= sub[s].end /\ t < now + 2 THEN cover[t] + 1 ELSE cover[t]], FALSE)
Refund(s) ==
  /\ sub[s].st = "active" /\ sub[s].end > now
  /\ StripeMoves(s, [sub[s] EXCEPT !.st = "ended", !.end = now], Unpay(sub[s].end), FALSE)

(* backend/routers/payment.py:2525-2900. The worker reads Stripe and the row,
   then writes. An event stays in flight until its write is done. *)
HookReads(h, e) ==
  /\ hook[h] = Idle /\ e \in ev
  /\ hook' = [hook EXCEPT ![h] = [on |-> e, live |-> Snap(e.s, sub[e.s]), row |-> row["a"]]]
  /\ UNCHANGED <<now, stripeV, googleV, moneyV, rowV, intent, play, app, seen, acct, countV>>

PaidShape(x) == x.st \in {"trial", "active", "due"}      \* "due" keeps its plan while Stripe retries
Projected(k) ==
  LET e == k.on
      others == {s \in Subs \ {e.s} : Running(s)}
      x == IF StaleGuard /\ PaidShape(e) THEN k.live ELSE e
  IN IF PaidShape(x) THEN [src |-> x.s, end |-> x.end]
     ELSE IF KeepNewer /\ k.row.src \notin {NONE, e.s} /\ k.row.end > now THEN k.row
     ELSE IF KeepNewer /\ others # {} THEN LET y == Sorted(others) IN [src |-> y, end |-> sub[y].end]
     ELSE [src |-> e.s, end |-> 0]                        \* Free, and still names the ended plan

Answered(e) == \/ ev' = ev \ {e} /\ UNCHANGED repeats
               \/ repeats < MaxRepeats /\ repeats' = repeats + 1 /\ UNCHANGED ev   \* sent again
HookWrites(h) ==
  /\ hook[h] # Idle /\ hook' = [hook EXCEPT ![h] = Idle]
  /\ LET k == hook[h]
         e == k.on IN
     IF acct # "open" \/ (PlayRow("a") /\ PaidShape(k.live) /\ Alive(e.s)) THEN
       \* deletion: payment.py _deletion_webhook_blocks_entitlement; Play: utils/play_stripe_guard.py:44
       IF Alive(e.s) /\ (acct = "open" \/ LateBuyStops)
       THEN /\ sub' = [sub EXCEPT ![e.s].st = "ended", ![e.s].end = now]
            /\ cover' = IF sub[e.s].st = "active" THEN Unpay(sub[e.s].end) ELSE cover
            /\ ev' = ev \ {e} /\ UNCHANGED <<repeats, row, linked>>
       ELSE Answered(e) /\ UNCHANGED <<sub, cover, row, linked>>
     ELSE IF BindingGuard /\ row["a"] # k.row
     THEN UNCHANGED <<sub, cover, ev, repeats, row, linked>>                       \* 503: delivered again
     ELSE /\ row' = [row EXCEPT !["a"] = Projected(k)] /\ linked' = TRUE
          /\ Answered(e) /\ UNCHANGED <<sub, cover>>
  /\ UNCHANGED <<now, googleV, after, pays, intent, ptr, owner, grant, play, app, seen, acct, deaths>>
HookDies(h) ==
  /\ hook[h] # Idle /\ deaths < MaxDeaths /\ hook' = [hook EXCEPT ![h] = Idle] /\ deaths' = deaths + 1
  /\ UNCHANGED <<now, stripeV, googleV, moneyV, rowV, intent, play, app, seen, acct, repeats>>

-----------------------------------------------------------------------------
(* GOOGLE PLAY *)

(* A replacement (another plan, or subscribing again before a cancelled period
   ends) is a new token linked to the old one, which Google ends at once. Google
   refuses it while the old one still waits for its acknowledgement. *)
Buy(u, p) ==
  /\ tok[p].st = "none" /\ pays < MaxPays /\ acct = "open" /\ NoPlay   \* paying takes longer than one worker run
  /\ \/ /\ ~\E q \in Tokens : tok[q].st \in {"on", "off", "hold"}
        /\ ~RowLive(u)                                     \* the app sells nothing to a paid plan
        /\ BothSheets \/ u # "a" \/ ~\E s \in Subs : Alive(s)      \* the app asks the server first
        /\ tok' = [tok EXCEPT ![p] = [st |-> "on", end |-> now + 1, ack |-> FALSE, link |-> NONE, by |-> u]]
        /\ cover' = Paid(now, 1, 1)
     \/ \E q \in Tokens \ {p} : \E n \in {1, 2} :
        /\ OnGoogle(q) /\ tok[q].ack /\ tok[q].by = u /\ tok[q].end = now + 1
        /\ tok' = [tok EXCEPT ![q].st = "exp", ![q].end = now,
                              ![p] = [st |-> "on", end |-> now + n, ack |-> FALSE, link |-> q, by |-> u]]
        /\ cover' = Paid(now + 1, n - 1, 1)
  /\ note' = note \cup {p} /\ pays' = pays + 1 /\ seen' = FALSE
  /\ UNCHANGED <<now, stripeV, after, rowV, intent, workV, app, acct, countV>>

GoogleMoves(p, r, money) ==
  /\ tok' = [tok EXCEPT ![p] = r] /\ note' = note \cup {p} /\ cover' = money /\ seen' = FALSE
  /\ UNCHANGED <<now, stripeV, after, pays, rowV, intent, workV, app, acct, countV>>
GoogleBoundary(p) ==
  /\ tok[p].st \in {"on", "off"} /\ tok[p].end = now
  /\ \/ GoogleMoves(p, [tok[p] EXCEPT !.st = "exp"], cover) /\ tok[p].st = "off"
     \/ GoogleMoves(p, [tok[p] EXCEPT !.end = now + 1], Paid(now, 1, 1)) /\ tok[p].st = "on"
     \/ GoogleMoves(p, [tok[p] EXCEPT !.st = "hold"], cover) /\ tok[p].st = "on"
HoldEnds(p) ==
  /\ tok[p].st = "hold"
  /\ \/ GoogleMoves(p, [tok[p] EXCEPT !.st = "on", !.end = now + 1], Paid(now, 1, 1))
     \/ GoogleMoves(p, [tok[p] EXCEPT !.st = "exp"], cover)
PlayCancel(p) == OnGoogle(p) /\ tok[p].st = "on" /\ GoogleMoves(p, [tok[p] EXCEPT !.st = "off"], cover)
PlayRefund(p) == OnGoogle(p) /\ GoogleMoves(p, [tok[p] EXCEPT !.st = "void", !.end = now], Unpay(tok[p].end))

(* backend/utils/play_billing.py verify_and_bind, apply_token, _settle, _grant,
   _revoke. A notification names the token's own account; the app of either
   account may try to restore any purchase it finds on the phone. *)
PlayReads(w, u, p, from) ==
  /\ play[w] = Idle /\ tok[p].st # "none"
  /\ \/ from = "note" /\ p \in note /\ u = tok[p].by
     \/ from = "app" /\ acct = "open" /\ (OnGoogle(p) \/ owner[p] = u)   \* the app, or the daily recheck
  /\ ~OwnerCheck \/ (tok[p].by = u /\ owner[p] \in {NONE, u})
  /\ play' = [play EXCEPT ![w] = [on |-> p, u |-> u, from |-> from, tok |-> tok[p], pc |-> "settle",
              card |-> u = "a" /\ linked /\ \E s \in Subs : Alive(s)]]
  /\ owner' = [owner EXCEPT ![p] = u] /\ note' = IF from = "note" THEN note \ {p} ELSE note
  /\ UNCHANGED <<now, stripeV, tok, moneyV, row, linked, ptr, grant, intent, hook, app, seen, acct, countV>>

Verdict(k) ==
  LET p == k.on
      u == k.u
      t == k.tok
      replaces == t.link # NONE /\ FixReplace /\ t.link = ptr[u]
  IN IF ~(t.st \in {"on", "off"} /\ t.end > now) THEN "remove"
     ELSE IF acct # "open" \/ k.card THEN "refuse"
     ELSE IF ptr[u] \notin {NONE, p} /\ ~replaces /\ PlayRow(u) THEN "refuse"
     ELSE "grant"
PlayDrop(w) == play' = [play EXCEPT ![w] = Idle]
PlayDone(w) == PlayDrop(w) /\ UNCHANGED note
StoreRow(k) == /\ row' = [row EXCEPT ![k.u] = [src |-> k.on, end |-> k.tok.end]]
            /\ ptr' = [ptr EXCEPT ![k.u] = k.on]
PlayWrites(w) == LET k == play[w] IN
  /\ k # Idle
  /\ IF k.pc = "store" THEN
       /\ PlayDone(w) /\ StoreRow(k) /\ UNCHANGED tok
     ELSE CASE Verdict(k) = "grant" ->
                 /\ play' = [play EXCEPT ![w].pc = "store"] /\ UNCHANGED <<note, row, ptr>>
                 /\ tok' = [tok EXCEPT ![k.on].ack = TRUE]     \* Google is told first
            [] Verdict(k) = "refuse" -> PlayDone(w) /\ UNCHANGED <<tok, row, ptr>>
            [] Verdict(k) = "remove" ->
                 /\ PlayDone(w) /\ UNCHANGED <<tok, ptr>>
                 /\ row' = IF ptr[k.u] = k.on /\ row[k.u].src = k.on
                           THEN [row EXCEPT ![k.u] = NoRow] ELSE row
  /\ seen' = (seen /\ (k.pc = "store" \/ Verdict(k) # "remove"))     \* the app asks again after a plan is taken away
  /\ UNCHANGED <<now, stripeV, moneyV, linked, owner, grant, intent, hook, app, acct, countV>>
PlayDies(w) == LET k == play[w] IN
  /\ k # Idle /\ deaths < MaxDeaths /\ PlayDrop(w) /\ deaths' = deaths + 1
  /\ note' = IF k.from = "note" THEN note \cup {k.on} ELSE note              \* not answered: sent again
  /\ UNCHANGED <<now, stripeV, tok, moneyV, rowV, intent, hook, app, seen, acct, repeats>>

-----------------------------------------------------------------------------
(* PREPAID, READERS, APP *)

(* backend/database/shopify_prepaid_grants.py claim and revoke_grant *)
Redeem == Prepaid /\ acct = "open" /\ grant = 0 /\ now < T /\ grant' = Min(now + 2, T + 1) /\ seen' = FALSE
  /\ UNCHANGED <<now, stripeV, googleV, moneyV, row, linked, ptr, owner, intent, workV, app, acct, countV>>
Revoke == Granted /\ grant' = now /\ seen' = FALSE
  /\ UNCHANGED <<now, stripeV, googleV, moneyV, row, linked, ptr, owner, intent, workV, app, acct, countV>>

(* backend/database/users.py:2914 get_user_valid_subscription. The usage meter,
   chat, transcription and batch all ask it. *)
Server(u) == RowLive(u) \/ (u = "a" /\ Granted)
(* backend-go/internal/api/entitlements/rules OrGranted; before it, the row alone *)
Go(u) == RowLive(u) \/ (FixGoGrant /\ u = "a" /\ Granted)

(* The app opens: backend/routers/users.py:1656 repairs a Free or lapsed row
   from Stripe, then the app shows the answer. On Android it first hands Google's
   purchases to the server; Settled below waits for that. *)
Findable == {s \in Subs : /\ Running(s) /\ sub[s].end > now
                          /\ row["a"].src = s \/ linked \/ (FixFirstBuy /\ intent)}
AppOpens ==
  /\ acct = "open"
  /\ LET heals == ~RowLive("a") /\ Findable # {}
         s == Sorted(Findable)
     IN /\ row' = IF heals THEN [row EXCEPT !["a"] = [src |-> s, end |-> sub[s].end]] ELSE row
        /\ linked' = (linked \/ heals)
        /\ app' = IF heals \/ Server("a") THEN "paid" ELSE "free"
  /\ seen' = TRUE
  /\ UNCHANGED <<now, stripeV, googleV, moneyV, ptr, owner, grant, intent, workV, acct, countV>>

-----------------------------------------------------------------------------
(* DELETION: backend/services/users/account_deletion.py:771-797. The worker may
   die between the two cancels; the reconciler runs both again. *)
AskDelete == acct = "open" /\ acct' = "closing" /\ seen' = FALSE
  /\ UNCHANGED <<now, stripeV, googleV, moneyV, rowV, intent, workV, app, countV>>
DeleteStripe(s) == acct = "closing" /\ Alive(s)
  /\ StripeMoves(s, [sub[s] EXCEPT !.st = "ended", !.end = now, !.asked = TRUE], cover, FALSE)
DeleteGoogle(p) == acct = "closing" /\ DeletePlay /\ tok[p].by = "a" /\ tok[p].st \in {"on", "hold"}
  /\ GoogleMoves(p, [tok[p] EXCEPT !.st = IF tok[p].st = "on" THEN "off" ELSE "exp"], cover)
DeleteDone == acct = "closing" /\ (\A s \in Subs : ~Alive(s))
  /\ (DeletePlay => \A p \in Tokens : tok[p].by = "a" => tok[p].st \notin {"on", "hold"})
  /\ acct' = "closed" /\ row' = [row EXCEPT !["a"] = NoRow] /\ grant' = 0
  /\ UNCHANGED <<now, stripeV, googleV, moneyV, linked, ptr, owner, intent, workV, app, seen, countV>>

-----------------------------------------------------------------------------
(* TIME. Stripe and Google finish a boundary before the next slot, a failed
   card is settled inside its slot, and Google refunds a purchase nobody
   acknowledged: https://developer.android.com/google/play/billing/integrate *)
Expire(p) == IF tok[p].st \in {"on", "off"} /\ ~tok[p].ack THEN [tok[p] EXCEPT !.st = "void", !.end = now] ELSE tok[p]
Lapsed(p) == Expire(p) # tok[p]
Tick ==
  /\ now < T /\ NoHook /\ NoPlay          \* a worker runs for minutes, a slot lasts weeks
  /\ \A s \in Subs : ~(Running(s) /\ sub[s].end = now) /\ sub[s].st # "due"
  /\ \A p \in Tokens : ~(tok[p].st \in {"on", "off"} /\ tok[p].end = now)
  /\ now' = now + 1 /\ seen' = FALSE
  /\ tok' = [p \in Tokens |-> Expire(p)] /\ note' = note \cup {p \in Tokens : Lapsed(p)}
  /\ cover' = [t \in Slots |-> IF \E p \in Tokens : Lapsed(p) /\ t >= now /\ t < tok[p].end /\ cover[t] > 0
                               THEN cover[t] - 1 ELSE cover[t]]
  /\ UNCHANGED <<stripeV, after, pays, rowV, intent, workV, app, acct, countV>>

Lose ==
  /\ Lossy
  /\ \/ \E e \in ev : ev' = ev \ {e} /\ UNCHANGED note
     \/ \E p \in note : note' = note \ {p} /\ UNCHANGED ev
  /\ UNCHANGED <<now, sub, tok, moneyV, rowV, intent, workV, app, seen, acct, countV>>

Next ==
  \/ \E s \in Subs : \/ \E iv \in {"month", "year"} : Checkout(s, iv, "active")
                     \/ Checkout(s, "month", "trial")
                     \/ Boundary(s) \/ Retry(s) \/ Cancel(s) \/ Resume(s) \/ ChangeInterval(s)
                     \/ Refund(s) \/ DeleteStripe(s)
  \/ \E h \in Hooks : HookWrites(h) \/ HookDies(h) \/ \E e \in ev : HookReads(h, e)
  \/ \E w \in Plays : PlayWrites(w) \/ PlayDies(w)
  \/ \E p \in Tokens : \/ GoogleBoundary(p) \/ HoldEnds(p) \/ PlayCancel(p) \/ PlayRefund(p) \/ DeleteGoogle(p)
                       \/ \E u \in Users : Buy(u, p) \/ \E w \in Plays : PlayReads(w, u, p, "note") \/ PlayReads(w, u, p, "app")
  \/ Redeem \/ Revoke \/ AppOpens \/ AskDelete \/ DeleteDone \/ Tick \/ Lose

(* Every retry keeps running; nobody is made to buy, cancel or open the app. *)
Fair ==
  /\ \A s \in Subs : WF_vars(Boundary(s)) /\ WF_vars(Retry(s)) /\ WF_vars(DeleteStripe(s))
  /\ \A p \in Tokens : WF_vars(GoogleBoundary(p)) /\ WF_vars(HoldEnds(p)) /\ WF_vars(DeleteGoogle(p))
  /\ \A s \in Subs : WF_vars(\E e \in ev : e.s = s /\ \E h \in Hooks : HookReads(h, e))
  /\ \A p \in Tokens : WF_vars(\E u \in Users, w \in Plays : PlayReads(w, u, p, "note"))
  /\ (\A h \in Hooks : WF_vars(HookWrites(h))) /\ (\A w \in Plays : WF_vars(PlayWrites(w)))
  /\ WF_vars(DeleteDone) /\ WF_vars(Tick)
Spec     == Init /\ [][Next]_vars
FairSpec == Spec /\ Fair

-----------------------------------------------------------------------------
(* THE PROMISES. Settled: the app has opened since the last outside change, it
   handed over what it found, and no worker is half way. Lost and late webhooks
   are still allowed, so the app alone must be enough. *)
Unhandled(p) == tok[p].st # "none" /\
  LET u == tok[p].by IN IF OnGoogle(p) THEN ~tok[p].ack \/ row[u] # [src |-> p, end |-> tok[p].end]
                        ELSE RowLive(u) /\ row[u].src = p
CanHandle(p) == ~OnGoogle(p) \/ LET u == tok[p].by IN      \* what PlayReads and PlayWrites would do now
  /\ ~(u = "a" /\ linked /\ \E s \in Subs : Alive(s))
  /\ \/ ptr[u] \in {NONE, p} \/ ~PlayRow(u)
     \/ tok[p].link # NONE /\ FixReplace /\ tok[p].link = ptr[u]
AppDone == /\ NoHook /\ NoPlay /\ seen /\ acct = "open"
           /\ \A p \in Tokens : ~(OnGoogle(p) /\ Unhandled(p) /\ CanHandle(p))
           /\ \A s \in Subs : ~(Running(s) /\ sub[s].end = now)
           /\ \A p \in Tokens : ~(tok[p].st \in {"on", "off"} /\ tok[p].end = now)
(* and the daily recheck has read a purchase whose last notification was lost *)
Settled == AppDone /\ \A p \in Tokens : ~Unhandled(p) \/ ~CanHandle(p)

PaidFor(u) == \/ u = "a" /\ (Granted \/ \E s \in Subs : Running(s) /\ sub[s].end > now)
              \/ \E p \in Tokens : tok[p].by = u /\ OnGoogle(p)
(* 1 *) PaidIsServed == Settled => \A u \in Users : PaidFor(u) => Server(u)
(* 1: a purchase is taken when the app hands it over, not a day later. Google
   refunds and ends one that stays unacknowledged. *)
        TakenAtOnce == AppDone => \A p \in Tokens :
                          OnGoogle(p) /\ ~(tok[p].by = "a" /\ \E s \in Subs : Alive(s)) => tok[p].ack
(* 2: Google gives back what was never acknowledged *)
        Returned(t)  == Cardinality({p \in Tokens : OnGoogle(p) /\ ~tok[p].ack /\ t < tok[p].end})
        PaidOnce     == Settled => \A t \in Slots : t >= now => cover[t] <= 1 + Returned(t)
(* 2 *) NoLateCharge == ~after
(* 3: with nothing left in flight, only a paid, trial or retrying plan is served *)
        StopsServed  == (Settled /\ ev = {} /\ note = {} /\ ~Lossy) => \A u \in Users :
                          Server(u) => PaidFor(u) \/ (u = "a" /\ \E s \in Subs : sub[s].st = "due")
(* 3: even when every message is lost, a plan ends on the date Stripe or Google gave *)
        EndsByDate   == \A u \in Users : RowLive(u) => row[u].end <= now + 2
(* 4 *) SameAnswer   == \A u \in Users : Go(u) = Server(u)
(* 4 *) AppAgrees    == (Settled /\ ev = {} /\ note = {}) => (app = "paid" => Server("a")) \/ now > 0
(* 5 *) CanManage    == Settled => \A s \in Subs : (Alive(s) /\ ~sub[s].cap) => CancelRoute(s)
(*   *) OneAccount   == \A p \in Tokens : Cardinality({u \in Users : row[u].src = p}) <= 1
(* 6 *) DeletedMeansFree ==
          (acct = "closed") ~> [](/\ \A s \in Subs : ~Alive(s)
                                  /\ \A p \in Tokens : tok[p].by = "a" => tok[p].st \notin {"on", "hold"})
(* 1 and 3, with no app at all: every message is delivered in the end *)
        CatchesUp == \A u \in Users : (PaidFor(u) /\ now = T) ~> (Server(u) \/ ~PaidFor(u) \/ acct # "open")
=============================================================================
