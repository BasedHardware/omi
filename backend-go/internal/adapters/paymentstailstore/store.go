// Package paymentstailstore implements deletion-fenced billing transactions and retry receipts.
package paymentstailstore

import (
	"context"
	"errors"
	"slices"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/paymentstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Store persists local state only. No SDK credentials are needed.
type Store struct {
	Docs  *docstore.Store
	Redis *redisx.Client
	Clock clock.Clock
}

type row = map[string]any

func field[T any](r row, k string) T {
	if v, ok := r[k].(T); ok {
		return v
	}
	var zero T
	return zero
}

func history(r row) bool {
	for _, k := range []string{"play_current_purchase", "play_pending_purchase", "play_billing_customer", "play_purchase_bound"} {
		if field[bool](r, k) || field[string](r, k) != "" {
			return true
		}
	}
	return false
}

func account(r row) paymentstail.Account {
	sub := field[row](r, "subscription")
	a := paymentstail.Account{
		Exists:       r != nil,
		Customer:     field[string](r, "stripe_customer_id"),
		Connect:      field[string](r, "stripe_account_id"),
		Default:      field[string](r, "default_payment_method"),
		Subscription: field[string](sub, "stripe_subscription_id"),
		Provider:     field[string](sub, "provider"),
		Plan:         field[string](sub, "plan"),
		Period:       field[int64](sub, "current_period_end"),
		Prepaid:      field[bool](sub, "prepaid"),
		PlayHistory:  history(r),
		Referred:     r["referral"] != nil,
	}
	if renewal := field[row](r, "stripe_renewal_state"); a.Subscription != "" && field[string](renewal, "subscription_id") == a.Subscription {
		a.RenewalRevision = field[string](renewal, "revision")
	}
	if pp := field[row](r, "paypal_details"); len(pp) > 0 {
		a.PayPal = &paymentstail.PayPal{Email: field[string](pp, "email"), URL: field[string](pp, "paypalme_url")}
	}
	return a
}

func (s *Store) fenced(ctx context.Context, c apix.Call, fn func(*docstore.Tx) error) error {
	err := s.Docs.Fenced(ctx, c, c.Tenant(), fn)
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return errors.Join(err, paymentstail.ErrOwnerDeleting)
	}
	return err
}

func (s *Store) user(ctx context.Context, c apix.Call, fn func(*docstore.Tx, docstore.Ref, row) error) error {
	ref, err := docstore.Doc("users", c.Tenant())
	if err != nil {
		return err
	}
	return s.fenced(ctx, c, func(tx *docstore.Tx) error {
		var r row
		if _, readErr := tx.Get(ref, &r); readErr != nil {
			return readErr
		}
		return fn(tx, ref, r)
	})
}

func window(tx *docstore.Tx, ref docstore.Ref) (paymentstail.Window, error) {
	var r row
	found, err := tx.Get(ref, &r)
	return paymentstail.Window{Present: found, Start: field[time.Time](r, "started_at"), End: field[time.Time](r, "expires_at"), Redeemed: r["redeemed_at"] != nil, Source: field[string](r, "source")}, err
}

// Account reads the offer and account at one version.
func (s *Store) Account(ctx context.Context, c apix.Call) (paymentstail.Account, error) {
	var a paymentstail.Account
	ref, err := docstore.Doc("new_owner_offers", c.Tenant())
	if err != nil {
		return a, err
	}
	err = s.user(ctx, c, func(tx *docstore.Tx, _ docstore.Ref, r row) error {
		a = account(r)
		w, e := window(tx, ref)
		a.Window = w
		return e
	})
	return a, err
}

// Save sets the first automatic default without overwriting an explicit choice.
func (s *Store) Save(ctx context.Context, c apix.Call, ch paymentstail.Change) error {
	return s.user(ctx, c, func(tx *docstore.Tx, ref docstore.Ref, r row) error {
		patch := row{}
		if ch.PayPal != nil {
			patch["paypal_details"] = ch.PayPal
		}
		if ch.Default != "" && (!ch.Auto || r["default_payment_method"] == nil) {
			patch["default_payment_method"] = ch.Default
		}
		if ch.Connect != "" {
			if old := field[string](r, "stripe_account_id"); old != "" && old != ch.Connect {
				return &paymentstail.ProviderError{Status: 409, Detail: "Account already linked"}
			}
			patch["stripe_account_id"] = ch.Connect
		}
		if len(patch) == 0 {
			return nil
		}
		return tx.Update(ref, patch)
	})
}

// Open creates at most one seven-day window and rechecks history inside the transaction.
func (s *Store) Open(ctx context.Context, c apix.Call, now time.Time, source string) (paymentstail.Window, error) {
	var w paymentstail.Window
	ref, err := docstore.Doc("new_owner_offers", c.Tenant())
	if err != nil {
		return w, err
	}
	err = s.user(ctx, c, func(tx *docstore.Tx, _ docstore.Ref, r row) error {
		existing, e := window(tx, ref)
		w = existing
		if e != nil || existing.Present || !account(r).Fresh() {
			return e
		}
		w = paymentstail.Window{Present: true, Start: now, End: now.Add(7 * 24 * time.Hour), Source: source}
		patch := row{"started_at": now, "expires_at": w.End, "last_call_sent_at": nil}
		if source != "" {
			patch["source"] = source
		}
		return tx.Create(ref, patch)
	})
	return w, err
}

// Assign preserves the first enrolled arm even on retries.
func (s *Store) Assign(ctx context.Context, c apix.Call, now time.Time, f paymentstail.Flags, create bool) (map[string]string, error) {
	var out map[string]string
	err := s.user(ctx, c, func(tx *docstore.Tx, ref docstore.Ref, r row) error {
		out = map[string]string{}
		tests := field[row](r, "paywall_tests")
		patch := row{}
		for _, test := range []struct {
			key, value string
			valid      []string
		}{
			{"trial_terms", f.TrialTerms, []string{"control", "yearly_only"}},
			{"placement", f.Placement, []string{"signup", "after_connect", "both"}},
		} {
			if !slices.Contains(test.valid, test.value) {
				continue
			}
			stored := field[string](field[row](tests, test.key), "arm")
			if slices.Contains(test.valid, stored) {
				out[test.key] = stored
			} else if create && f.TrialEligible && account(r).Fresh() {
				out[test.key] = test.value
				patch["paywall_tests."+test.key] = row{"arm": test.value, "assigned_at": now}
			}
		}
		if len(patch) == 0 {
			return nil
		}
		return tx.Update(ref, patch)
	})
	return out, err
}

// Refer atomically grants the one-time desktop trial.
func (s *Store) Refer(ctx context.Context, c apix.Call, now time.Time, referrer string) (bool, error) {
	tenant := c.Tenant()
	var granted bool
	err := s.user(ctx, c, func(tx *docstore.Tx, ref docstore.Ref, r row) error {
		a := account(r)
		granted = a.Free() && !a.Referred && tenant != referrer
		if !granted {
			return nil
		}
		end := now.Add(30 * 24 * time.Hour).Unix()
		return tx.Merge(ref, row{"subscription": row{"plan": "unlimited_v2", "status": "active", "current_period_start": now.Unix(), "current_period_end": end, "cancel_at_period_end": true}, "referral": row{"program": "omi_pro_month_v1", "referrer_uid": referrer, "claimed_at": now.Unix(), "trial_ends_at": end}})
	})
	return granted, err
}
