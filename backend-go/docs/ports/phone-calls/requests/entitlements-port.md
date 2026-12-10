# Request: the plan a user's request is served under

To: the lane that ports billing and subscriptions. From: `gp-20-phonecalls`.

Every user route of this unit starts by asking which phone-call profile the caller's plan
has. Python answers through `database/users.py` `get_user_valid_subscription` and
`database/phone_call_config.py` `is_paid_phone_call_plan`.

The family asks one question through one port:

```go
// Entitlements resolves the caller's valid plan. The rule belongs to the billing unit.
type Entitlements interface {
	// Plan returns the caller's phone-call profile and the catalog's limits for it.
	Plan(ctx context.Context, call apix.Call) (rules.Plan, error)
}
```

`rules.Plan` is the plan's phone-call profile (`free` or `paid`) and that profile's limits
from `config/plan_catalog.json` (`allocation_profiles.phone_calls`: today free is 0 calls a
month and 300 seconds a call, paid is unlimited). This unit owns what follows from them:
the `phone_call_config/default` overlay and the month's counter. It does not own which plan
a user is on or what the catalog says: a valid subscription depends on the period end, on
default provisioning, on promotional grants and on the catalog, and a second copy of those
rules here would be a second place that decides who gets a paid feature.

Until an adapter exists, `phonecallstore.UnportedPlans` answers every call with
`phonecalls.ErrPlansUnported`, and the routes answer 500, reason `plans_unported`
(`TestUntilPlansArePortedEveryUserRouteIsRefusedWithADeclaredReason`). The unit therefore
cannot serve a user request, and no corpus case with a user principal can pass, until this
port has an implementation.

What the adapter must keep, from reading the Python at `e9e08bd04a0`:

- No plan, an unknown plan name or a plan with no `phone_calls_profile` is `free`.
- A paid plan whose `current_period_end` has passed is `free`
  (`phone-calls-verify-paid-period-ended`).
- Python's read can write a default subscription onto a user document that has none
  (`provision=True`). The corpus seeds an explicit subscription on every user so that no case
  depends on that write; whether the Go read provisions is the billing unit's decision.
- An unreadable subscription is an error, not `free` and not `paid`: the family turns it
  into a 5xx and makes no call.
