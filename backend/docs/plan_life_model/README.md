# Plan life model

`PlanLife.tla` is an exact model of what one person pays and what they get: Stripe, Google Play, a prepaid grant, a
second account on the same phone, account deletion, and the services that read the plan. TLC visits every order of
those events. Webhooks arrive late, twice, out of order or never, and a worker can die between any two writes. Each
action cites the code it stands for; when that code changes order, change the action too.

iPhone buyers pay through Stripe, so there is no separate Apple purchase to model.

## Run it

Needs Java and `tla2tools.jar` from the TLA+ project's releases (v1.8.0). The jar is not kept here.

    java -Xmx6g -cp tla2tools.jar tlc2.TLC -workers auto -config Play.cfg PlanLife.tla

`Stripe.cfg` buys twice, `Play.cfg` replaces a purchase, `Mixed.cfg` uses both shops, and `Liveness.cfg` checks that
nothing waits for ever.

## What it found

Set the constant to `FALSE` to see the code before the fix, and the shortest order that breaks it.

| Constant | Broken promise | Shortest order | Test |
|---|---|---|---|
| `FixFirstBuy` | `PaidIsServed` | buy with a card for the first time, open the app before the webhook lands | `tests/unit/test_stripe_missing_customer.py` |
| `FixGoGrant` | `SameAnswer` | redeem a prepaid grant | `convstore_test.go`, `entitlements/rules/plan_test.go` |
| `FixReplace` | `TakenAtOnce` | buy on Google Play, buy a replacement while the first period runs, open the app | `tests/unit/test_play_billing.py` |

`FixReplace` corrects itself without the fix: the daily recheck ends the old row, which leaves the person on Free, and
a later one takes the replacement. The app does not offer a Google Play subscriber a second purchase, so this
needs an out-of-date screen or a change made on Google's side.

## Deliberate faults

Each guard below is `TRUE` in the configurations. `FALSE` must break a promise; if it does not, the model is too weak.

| Constant | Broken promise |
|---|---|
| `StaleGuard`, `KeepNewer` | `PaidIsServed` |
| `BindingGuard` (`Hooks = {h1, h2}`) | `StopsServed` |
| `CheckoutGuard` | `PaidOnce` |
| `StopUnpaid` | `NoLateCharge` |
| `OwnerCheck` (`Users = {"a", "b"}`) | `OneAccount` |
| `LateBuyStops`, `DeletePlay` (`Liveness.cfg`) | `DeletedMeansFree` |

## What the results rest on

- `CheckoutGuard` and `BindingGuard` are rollouts that are switched on outside this repository. Without the first, a
  buyer whose webhook is lost can pay twice, and `FixFirstBuy` has no record to look in.
- `StopUnpaid` is an open change (#30355), modelled as merged.
- `StopsServed` is checked when no message is lost. When a refund's message is lost, the plan runs to the end of the
  period (`EndsByDate`).
- `BothSheets = TRUE` lets a card page and Google's sheet be open at once. Both can then be paid, and the cancel button
  leads only to Google. The server alerts and tells the person, and a person refunds one of them:
  `docs/runbooks/play-billing-double-charge.md`.
- `RenewInWrite = TRUE` lets a renewal fall between one webhook's read and its write. The row can then end a period
  early until the renewal's own event or the next app open.
- After deletion, a payment made on a page that was already open is cancelled by its webhook, so `DeletedMeansFree`
  needs that webhook to arrive.
- A purchase takes longer than one worker run, and a worker run is much shorter than a billing period.

Not modelled: prices and currencies, limits inside a plan, the first-week offer, creator apps, the no-card prepaid
subscription, two Stripe customers for one person, Google's grace period and pauses.
