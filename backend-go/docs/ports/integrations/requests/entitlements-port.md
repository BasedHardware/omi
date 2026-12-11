# Request: messaging channel admission

To: `gp-27-entitlements`. From: `gp-36-integrations`.

`GET /v1/messaging/links` and `POST /v1/messaging/link-proofs` call `require_access(uid, channel)`
(`backend/utils/messaging/access.py:49-65`). It checks the kill-switch doc
(`OMI_MESSAGING_KILL_SWITCH_DOC`, `:30-38`), the cohort, the deletion status, a valid paid
subscription read with `provision=False` (`:54-56`), and the channel's plan list
(`config/messaging.py` `channel_policy`). The phone-calls unit asked for the same plan read
([phone-calls entitlements-port](../../phone-calls/requests/entitlements-port.md)).

Asked for: `Plan(ctx, call) (rules.Plan, error)` from that request, plus the plan's identifier so
this unit can apply `channel_policy(...)["plans"]`. The kill switch and the cohort stay in this
unit. Until the port exists, rows 7 and 22 answer `500` with reason `plans_unported` and write
nothing.
