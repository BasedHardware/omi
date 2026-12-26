// Package paymentstore implements the storage ports of the payments API.
package paymentstore

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/payments"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Config selects the same entitlement read policy used by the billing API.
type Config struct {
	RetireProAlias, ReferralCampaign bool
	RolloutStage, BYOKPepper         string
}

// Store reads the account and billing views from the owner's fenced snapshot.
type Store struct {
	docs   *docstore.Store
	clock  clock.Clock
	config Config
}

// New binds billing operations to the caller’s Firestore store.
func New(docs *docstore.Store, clk clock.Clock, config Config) *Store {
	return &Store{docs: docs, clock: clk, config: config}
}

var _ payments.Entitlements = (*Store)(nil)

func (s *Store) read(ctx context.Context, call apix.Call, read func(docstore.TenantReadTx) error) error {
	return readError(s.docs.ReadTenant(ctx, call, read))
}

// Offers and rollout cohorts live outside users/{uid}. Fence those reads
// against deletion in the same transaction as the top-level document.
func (s *Store) readExternal(ctx context.Context, call apix.Call, read func(*docstore.Tx) error) error {
	return readError(s.docs.FencedRead(ctx, call, call.Tenant(), read))
}

func readError(err error) error {
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return errors.Join(err, payments.ErrOwnerDeleting)
	}
	return err
}

// Current reads the stored billing subscription.
func (s *Store) Current(ctx context.Context, call apix.Call) (payments.Account, error) {
	return s.current(ctx, call, false)
}

// Catalog reads both the stored and period-valid billing subscription.
func (s *Store) Catalog(ctx context.Context, call apix.Call) (payments.Account, error) {
	return s.current(ctx, call, true)
}

func (s *Store) current(ctx context.Context, call apix.Call, validPlan bool) (payments.Account, error) {
	var account payments.Account
	err := s.read(ctx, call, func(tx docstore.TenantReadTx) error {
		var err error
		var user map[string]any
		if _, err = tx.Get(nil, &user); err != nil {
			return err
		}
		account, err = s.account(user, validPlan)
		return err
	})
	return account, err
}

func (s *Store) account(user map[string]any, validPlan bool) (payments.Account, error) {
	sub, err := rules.ParseSubscription(user, s.config.RetireProAlias)
	if err != nil {
		return payments.Account{}, err
	}
	var valid string
	if validPlan {
		var grant any
		if s.config.ReferralCampaign {
			grant = user["referral_campaign_grant"]
		}
		valid, err = sub.ValidPlan(s.clock.Now(), grant)
		if err != nil {
			return payments.Account{}, err
		}
	}
	stored := field[map[string]any](user, "subscription")
	subscription := field[string](stored, "stripe_subscription_id")
	customer := field[string](user, "stripe_customer_id")
	return payments.Account{
		Plan: sub.Plan, ValidPlan: valid, Active: sub.Active, CancelAtPeriodEnd: sub.CancelAtPeriodEnd, PeriodEnd: sub.End,
		StripeSubscription: subscription, StripeCustomer: customer, PlayHistory: hasPlayHistory(user),
	}, nil
}

func field[T any](row map[string]any, name string) T {
	if value, ok := row[name].(T); ok {
		return value
	}
	var zero T
	return zero
}

func hasPlayHistory(user map[string]any) bool {
	for _, field := range []string{"play_current_purchase", "play_pending_purchase", "play_billing_customer", "play_purchase_bound"} {
		switch value := user[field].(type) {
		case bool:
			if value {
				return true
			}
		case string:
			if value != "" {
				return true
			}
		}
	}
	return false
}

// NewOwner reads the persisted offer and eligibility from the same snapshot.
func (s *Store) NewOwner(ctx context.Context, call apix.Call) (payments.Account, payments.Window, error) {
	ref, err := docstore.Doc("new_owner_offers", call.Tenant())
	if err != nil {
		return payments.Account{}, payments.Window{}, err
	}
	var account payments.Account
	var offer payments.Window
	owner, err := docstore.Doc("users", call.Tenant())
	if err != nil {
		return account, offer, err
	}
	err = s.readExternal(ctx, call, func(tx *docstore.Tx) error {
		var user map[string]any
		if _, readErr := tx.Get(owner, &user); readErr != nil {
			return readErr
		}
		var accountErr error
		account, accountErr = s.account(user, true)
		if accountErr != nil {
			return accountErr
		}
		var fields map[string]any
		if _, readErr := tx.Get(ref, &fields); readErr != nil {
			return readErr
		}
		offer.Present = len(fields) != 0
		offer.Started = field[time.Time](fields, "started_at")
		offer.Expires = field[time.Time](fields, "expires_at")
		offer.Redeemed = fields["redeemed_at"] != nil
		return nil
	})
	return account, offer, err
}
