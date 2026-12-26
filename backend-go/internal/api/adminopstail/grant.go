package adminopstail

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (q *request) grantDigest() string {
	var hours any
	if q.credit.Hours != nil {
		n := *q.credit.Hours
		encoded := strconv.FormatFloat(n, 'g', -1, 64)
		if !strings.ContainsAny(encoded, "e.") {
			encoded += ".0"
		}
		hours = json.Number(encoded)
	}
	return Digest(Object{"uid": q.UID, "hours": hours, "seconds": q.credit.Seconds, "expires_days": q.credit.Days, "allow_partial": q.credit.Partial, "namespace": q.credit.Namespace})
}

func (o *CreditOptions) decodeGrant(fields Object) []apix.Issue {
	o.Namespace = "batch_pipeline_prod"
	o.Days = 30
	var issues []apix.Issue
	for _, key := range []string{"hours", "seconds", "expires_days"} {
		v, ok := fields[key]
		if !ok || v == nil && key != "expires_days" {
			continue
		}
		n, issue := grantValue(key, v)
		if issue != nil {
			issues = append(issues, *issue)
			continue
		}
		switch key {
		case "hours":
			o.Hours = &n
		case "seconds":
			secs := int(n)
			o.Seconds = &secs
		case "expires_days":
			o.Days = int(n)
		}
	}
	if v, exists := fields["allow_partial"]; exists {
		partial, bad := bodyBool(v)
		o.Partial = partial
		if len(bad) > 0 {
			bad[0].Loc[1] = "allow_partial"
			issues = append(issues, bad...)
		}
	}
	if v, exists := fields["namespace"]; exists {
		if name, ok := v.(string); ok {
			o.Namespace = name
		} else {
			issues = append(issues, apix.Issue{Type: "string_type", Msg: "Input should be a valid string", Loc: []any{"body", "namespace"}, Input: v})
		}
	}
	return issues
}

func grantValue(key string, v any) (float64, *apix.Issue) {
	e := apix.Issue{Loc: []any{"body", key}, Input: v, Type: "int_type", Msg: "Input should be a valid integer"}
	if key == "hours" {
		e.Type, e.Msg = "float_type", "Input should be a valid number"
	}
	switch x := v.(type) {
	case bool:
		if x {
			return 1, nil
		}
		return 0, nil
	case string:
		n, err := strconv.ParseFloat(strings.TrimSpace(x), 64)
		if err != nil || math.IsInf(n, 0) || math.IsNaN(n) || key != "hours" && (math.Trunc(n) != n || strings.ContainsAny(x, "eE")) {
			if key == "hours" {
				e.Type = "float_parsing"
				e.Msg += ", unable to parse string as a number"
			} else {
				e.Type = "int_parsing"
				e.Msg += ", unable to parse string as an integer"
			}
			return 0, &e
		}
		return n, nil
	case float64:
		if key != "hours" && math.Trunc(x) != x {
			e.Type = "int_from_float"
			e.Msg += ", got a number with a fractional part"
			return 0, &e
		}
		return x, nil
	default:
		return 0, &e
	}
}

func creditConflict(record *Outcome, msg string) error {
	record.ErrorType = "CreditCommandError"
	return fault(409, msg)
}

func (p Ports) grant(ctx context.Context, c apix.Call, q request, record *Outcome) (Object, error) {
	now := p.Clock.Now().UTC()
	seconds := q.credit.duration()
	if seconds <= 0 {
		return nil, creditConflict(record, "the grant must be positive")
	}
	days := q.credit.Days
	if days < 1 || days > 90 {
		return nil, creditConflict(record, "--expires-days must be between 1 and 90")
	}
	pending, err := p.Customer.DeletionPending(ctx, c, q.UID)
	if err != nil {
		return nil, err
	}
	if pending {
		return nil, creditConflict(record, "account deletion is pending")
	}
	raw, found, err := p.Balance.Credit(ctx, c, q.UID)
	if err != nil {
		return nil, err
	}
	if !found {
		return nil, creditConflict(record, "account not found")
	}
	grants := creditView(raw, now)
	if len(grants) > 0 && grants[0]["malformed"] != nil {
		return nil, creditConflict(record, fmt.Sprintf("the stored credit is unreadable (%s); see status, revoke the bad key", grants[0]["malformed"]))
	}
	before, err := p.allowance(ctx, c, q.UID, grants, now)
	if err != nil {
		record.ErrorType = "MalformedDocError"
		return nil, err
	}
	held, err := p.parked(ctx, c, q, record)
	if err != nil {
		return nil, err
	}
	if before["allowance_seconds"] == nil {
		return nil, creditConflict(record, "the plan is unlimited; a credit would never be spent")
	}
	used, ok := before["used_seconds"].(*int64)
	if !ok || used == nil {
		return nil, creditConflict(record, "this month's usage is unreadable; no baseline to grant against")
	}
	entry := Object{"seconds": seconds, "granted_at": now.Unix(), "expires_at": now.Unix() + int64(days)*86400, "baseline_seconds": *used, "allowance_seconds": before["allowance_seconds"]}
	covers := held["held_scan_truncated"] == false && grantNumber(before, "credit_usable_seconds")+seconds >= grantNumber(held, "held_seconds")
	digest := Digest(raw)
	record.Before = &digest
	record.Summary = Object{"grant_seconds": seconds, "expires_days": days, "held_units": held["held_units"], "held_seconds": held["held_seconds"], "covers_held": covers, "switch_enabled": p.Config.CreditEnabled}
	preview := maps.Clone(entry)
	preview["action_id"] = q.ID
	plan := Object{"uid": q.UID, "grant": preview, "before": before, "covers_held": covers, "switch_enabled": p.Config.CreditEnabled, "release": "held units are re-offered at the owner's next hold check (about 5 minutes)"}
	maps.Copy(plan, held)
	if !q.Apply {
		plan["dry_run"], plan["apply_would_refuse"] = true, !covers && !q.credit.Partial
		return plan, nil
	}
	if !covers && !q.credit.Partial {
		return nil, creditConflict(record, "the grant does not cover the parked audio (or the scan was truncated), which would all be released; raise it or pass --allow-partial")
	}
	return p.applyCredit(ctx, c, q, record, now, retained(grants, now), entry, plan)
}

func (p Ports) applyCredit(ctx context.Context, c apix.Call, q request, record *Outcome, now time.Time, stored, entry, plan Object) (Object, error) {
	digest := *record.Before
	stored[q.ID] = entry
	if err := p.Balance.Grant(ctx, c, q.UID, digest, stored, p.Clock.Now().UTC()); err != nil {
		if errors.Is(err, ErrCreditChanged) {
			return nil, creditConflict(record, err.Error())
		}
		return nil, err
	}
	after, _, err := p.Balance.Credit(ctx, c, q.UID)
	if err != nil {
		return nil, err
	}
	if Digest(object(after)[q.ID]) != Digest(entry) {
		return nil, creditConflict(record, "the grant did not read back")
	}
	afterDigest := Digest(after)
	record.After = &afterDigest
	record.Summary["granted"] = true
	plan["granted"], plan["grants"] = true, creditView(stored, now)
	plan["after"], err = p.allowance(ctx, c, q.UID, creditView(after, now), now)
	return plan, err
}

func retained(grants []Object, now time.Time) Object {
	stored := Object{}
	var floor int64
	for _, g := range grants {
		if grantNumber(g, "expires_at") > now.Unix() {
			first := time.Unix(grantNumber(g, "granted_at"), 0).UTC()
			floor = time.Date(first.Year(), first.Month(), 1, 0, 0, 0, 0, time.UTC).Unix()
			break
		}
	}
	if floor == 0 {
		return stored
	}
	for _, g := range grants {
		if grantNumber(g, "expires_at") > floor || grantNumber(g, "expires_at") > now.Unix() {
			stored[text(g["action_id"])] = pick(g, "seconds", "granted_at", "expires_at", "baseline_seconds", "allowance_seconds")
		}
	}
	return stored
}

func (o *CreditOptions) duration() int64 {
	if o.Hours != nil {
		return int64(math.RoundToEven(*o.Hours * 3600))
	}
	return int64(*o.Seconds)
}
