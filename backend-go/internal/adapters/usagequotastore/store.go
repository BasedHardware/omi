// Package usagequotastore reads the desktop chat quota snapshot as Python's
// utils/subscription.py get_chat_quota_snapshot(provision=False) does: one projected
// user read and the current UTC month's llm_usage days, with no deletion-fence read.
package usagequotastore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/payments/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// errMalformed stands for a Python exception on the route: a 500 there and here.
var errMalformed = errors.New("usagequota: malformed stored value")

// Store implements userstail.QuotaReader.
type Store struct {
	docs  *docstore.Store
	clock clock.Clock
}

// New builds the reader from apid's shared Firestore client.
func New(docs *docstore.Store, c clock.Clock) *Store { return &Store{docs: docs, clock: c} }

// plan is one row of backend/config/plan_catalog.json's chat allocation.
type plan struct {
	display string
	cents   bool // unit usd_cent, else question
	limit   int64
	overage bool
}

// catalog is plan_catalog.json revision 13's chat allocation for id (TestCatalogMatchesPython pins it;
// the route precondition in deploy/apid/waves.json requires Python's legacy chat-limit overlays unset).
func catalog(id string) (plan, bool) {
	switch id {
	case "basic":
		return plan{"Free", false, 30, false}, true
	case "unlimited":
		return plan{"Neo", false, 200, true}, true
	case "architect":
		return plan{"Architect", true, 40000, true}, true
	case "operator":
		return plan{"Pro", false, 500, true}, true
	case "plus":
		return plan{"Plus", false, 200, false}, true
	case "unlimited_v2":
		return plan{"Omi Pro", false, 1000, false}, true
	}
	return plan{}, false
}

// Quota returns the snapshot unrounded; the handler rounds as the router does.
func (s *Store) Quota(ctx context.Context, call apix.Call, _ string) (userstail.Quota, error) {
	now := s.clock.Now().UTC()
	var user map[string]any
	if _, err := s.docs.ReadTenantRoot(ctx, call, []string{"subscription", "stripe_renewal_state", "subscription_promo"}, &user); err != nil {
		return userstail.Quota{}, err
	}
	id, err := validPlan(user, now)
	if err != nil {
		return userstail.Quota{}, err
	}
	start := time.Date(now.Year(), now.Month(), 1, 0, 0, 0, 0, time.UTC)
	next := start.AddDate(0, 1, 0)
	questions, cost, err := s.month(ctx, call, start, next)
	if err != nil {
		return userstail.Quota{}, err
	}
	p, _ := catalog(id)
	reset := next.Unix()
	q := userstail.Quota{Plan: p.display, Type: id, Unit: "questions", Used: float64(questions), Reset: &reset, Overage: p.overage}
	limit := float64(p.limit)
	if p.cents {
		q.Unit, q.Used, limit = "cost_usd", pyRound4(cost), float64(p.limit)/100
	}
	q.Limit, q.Allowed = &limit, q.Used < limit
	return q, nil
}

// month sums the current month's days: ids in [YYYY-MM-01, next YYYY-MM-01).
func (s *Store) month(ctx context.Context, call apix.Call, start, next time.Time) (int64, float64, error) {
	const page = 500
	from, until, after := start.Format(time.DateOnly), next.Format(time.DateOnly), ""
	var total sum
	for {
		rows, err := s.docs.ScanTenantRangeUnfenced(ctx, call, "llm_usage", from, until, after, page)
		if err != nil {
			return 0, 0, err
		}
		for _, row := range rows {
			if err := total.add(row.Fields); err != nil {
				return 0, 0, err
			}
		}
		if len(rows) < page {
			return total.questions, total.cost, nil
		}
		after = lastID(rows[len(rows)-1].Path)
	}
}

func lastID(path string) string {
	for i := len(path) - 1; i >= 0; i-- {
		if path[i] == '/' {
			return path[i+1:]
		}
	}
	return path
}

// validPlan is get_user_valid_subscription(provision=False) with promotions: the
// stored row (lax-parsed as Pydantic does), the promo floor, then period validity.
func validPlan(user map[string]any, now time.Time) (string, error) {
	sub, err := rules.ParseSubscription(user, false) // "pro" is Architect: the usage-quota route precondition (waves.json) requires LADDER_V1_RETIRE_PRO_ALIAS_ENABLED unset.
	if err != nil {
		return "", errMalformed
	}
	if promo := asRow(user["subscription_promo"]); len(promo) > 0 && !activePaid(sub, now) {
		projected, granted, err := promoGrant(promo, now)
		if err != nil {
			return "", err
		}
		if granted {
			sub = projected
		}
	}
	if sub.Plan == "basic" {
		return "basic", nil
	}
	if sub.End != nil && *sub.End != 0 && !time.Unix(*sub.End, 0).Before(now) {
		return sub.Plan, nil
	}
	return "basic", nil
}

// activePaid is config/subscription_promo.py _has_active_paid_access on the parsed row.
func activePaid(sub rules.Subscription, now time.Time) bool {
	if sub.Plan == "basic" || !sub.Active {
		return false
	}
	return sub.End == nil || float64(*sub.End) >= seconds(now)
}

// promoGrant is promo_subscription_payload: granted is false when the grant is invalid or
// not current.
func promoGrant(promo map[string]any, now time.Time) (rules.Subscription, bool, error) {
	none := rules.Subscription{}
	if status, set := promo["status"]; set && status != nil && status != "active" {
		return none, false, nil
	}
	id := asString(promo["plan"])
	if _, known := catalog(id); !known || id == "basic" {
		return none, false, nil
	}
	expires, ok, err := timestamp(promo["expires_at"])
	if err != nil || !ok {
		return none, false, err
	}
	granted, hasGrant, err := timestamp(promo["granted_at"])
	if err != nil {
		return none, false, err
	}
	if promo["granted_at"] != nil && !hasGrant {
		return none, false, nil
	}
	if hasGrant && float64(granted) > seconds(now) || float64(expires) <= seconds(now) {
		return none, false, nil
	}
	return rules.Subscription{Plan: id, Active: true, End: &expires}, true, nil
}

// timestamp is _parse_timestamp: positive whole seconds, ok false otherwise. int() of a
// non-finite float raises in Python, so it is malformed here.
func timestamp(value any) (int64, bool, error) {
	var ts int64
	switch v := value.(type) {
	case time.Time:
		ts = v.Unix()
	case int64:
		ts = v
	case float64:
		n, err := truncate(v)
		if err != nil {
			return 0, false, err
		}
		ts = n
	default:
		return 0, false, nil
	}
	return ts, ts > 0, nil
}

func asRow(v any) map[string]any {
	if m, ok := v.(map[string]any); ok {
		return m
	}
	return nil
}

func asString(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func seconds(t time.Time) float64 { return float64(t.UnixNano()) / 1e9 }
