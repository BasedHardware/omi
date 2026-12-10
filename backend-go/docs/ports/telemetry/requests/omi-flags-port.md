# Request: the maintenance_notice rule from the flags unit

To: `gp-00-captain` (for whichever lane ports `utils/omi_flags`). From: `gp-14-telemetry`.

Routes 16 (`GET /v1/announcements/pending`) and 17 (`POST …/dismiss`) consult the flag rule
`maintenance_notice` (`backend/utils/maintenance_notice.py`, called from
`backend/routers/announcements.py`). The unit has a port for it:

```go
type Notices interface {
    // Rule reports whether the maintenance_notice rule admits the caller, with the
    // caller's payload and the rule's own payload (the dismissal accepts either's id).
    Rule(ctx context.Context, call apix.Call) (NoticeRule, error)
}
type NoticeRule struct {
    Admits      bool
    Payload     string // the rule's payload for this caller, when it admits
    RulePayload string // the rule's payload whoever the caller is
}
```

Parsing the payload, its time window and its ids are pure rules here
(`rules.ParseNotice`, tested against Python by `TestParseNoticeMatchesPython`). What is
missing is the flag snapshot and the per-uid admission, which belong to the flags unit.

Until a flags adapter exists the mount file passes `telemetrystore.NoNotices{}`: the rule
is off for everyone, which is also Python's behaviour when the flag store has no such rule.
I could not read the production flag store, so I do not know whether a notice is live.
If one is, routes 16 and 17 must not ramp before this port is filled.
