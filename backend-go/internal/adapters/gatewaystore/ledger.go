package gatewaystore

import (
	"context"
	"errors"
	"os"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	attemptsTTLEnv   = "LLM_GATEWAY_ATTEMPTS_TTL"
	attemptsTTLField = "ledger_expires_at"
	attemptsTTL      = 30 * 24 * time.Hour
)

func attemptsTTLEnabled() bool {
	switch strings.ToLower(strings.TrimSpace(os.Getenv(attemptsTTLEnv))) {
	case "off", "false", "0", "no", "disabled":
		return false
	default:
		return true
	}
}

// Record writes one request's attempts and their per-user-day rollup in one transaction,
// fenced by the owner's deletion marker. Nothing is written for an account being deleted.
func (s *Store) Record(ctx context.Context, call apix.Call, owner string, entries []gateway.LedgerEntry) gateway.Delivery {
	if owner == "" {
		if call.Tenant() != "" || call.Err() != nil {
			return gateway.DeliveryFailed
		}
		return ledgerDelivery(s.db.Global(ctx, func(tx *docstore.GlobalTx) error {
			for _, entry := range entries {
				if entry.Invocation.Caller.UserUID != "" {
					return docstore.ErrPath
				}
				if err := s.createAttempt(tx.Create, entry, rules.Subscription{}); err != nil {
					return err
				}
			}
			return nil
		}))
	}
	err := s.db.Fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		sub, err := s.subscription(tx, owner)
		if err != nil {
			return err
		}
		return s.writeEntries(tx, entries, sub)
	})
	return ledgerDelivery(err)
}

func ledgerDelivery(err error) gateway.Delivery {
	switch {
	case err == nil:
		return gateway.DeliveryWritten
	case errors.Is(err, docstore.ErrOwnerDeleting):
		return gateway.DeliveryAccountDeleted
	case errors.Is(err, docstore.ErrExists):
		return gateway.DeliveryDuplicate
	}
	return gateway.DeliveryFailed
}

// subscription reads the owner's plan once, inside the transaction that writes the ledger.
func (s *Store) subscription(tx *docstore.Tx, owner string) (rules.Subscription, error) {
	ref, err := docstore.Doc(usersCollection, owner)
	if err != nil {
		return rules.Subscription{}, err
	}
	var user struct {
		Subscription map[string]any `firestore:"subscription"`
	}
	found, err := tx.Get(ref, &user)
	if err != nil || !found {
		return rules.Subscription{}, err
	}
	plan, hasPlan := user.Subscription["plan"].(string)
	return rules.Subscription{UserExists: true, HasPlan: hasPlan && rules.PyStrip(plan) != "", Plan: plan}, nil
}

// writeEntries creates one immutable document per attempt and merges their rollups. An
// attempt's id is its invocation and ordinal, so the same attempt can not be stored twice.
func (s *Store) writeEntries(tx *docstore.Tx, entries []gateway.LedgerEntry, sub rules.Subscription) error {
	rollups := map[string]rules.Rollup{}
	var order []string
	for _, entry := range entries {
		if err := s.createAttempt(tx.Create, entry, sub); err != nil {
			return err
		}
		rollup, ok := rules.RollupFor(entry.Invocation, entry.Attempt, entry.Priced, sub, s.plans, uidHash(entry.Invocation.Caller.UserUID))
		if !ok {
			continue
		}
		if earlier, seen := rollups[rollup.Key]; seen {
			rollup = rules.MergeRollups(earlier, rollup)
		} else {
			order = append(order, rollup.Key)
		}
		rollups[rollup.Key] = rollup
	}
	for _, key := range order {
		ref, err := docstore.Doc(userDaysCollection, key)
		if err != nil {
			return err
		}
		deltas := make(map[string]any, len(rollups[key].Increments))
		for name, delta := range rollups[key].Increments {
			deltas[name] = delta
		}
		if err := errors.Join(tx.Merge(ref, rollups[key].Fields), tx.IncrementCounters(ref, deltas)); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) createAttempt(create func(docstore.Ref, any) error, entry gateway.LedgerEntry, sub rules.Subscription) error {
	ref, err := docstore.Doc(attemptsCollection, rules.AttemptID(entry.Invocation.ID, entry.Attempt.Ordinal))
	if err != nil {
		return err
	}
	doc := rules.Event(entry.Invocation, entry.Attempt, entry.Priced, sub, s.plans)
	if attemptsTTLEnabled() {
		// Internal finance ledger TTL only; never uses expires_at (reserved for notes_v2_* claim docs).
		doc[attemptsTTLField] = s.clock.Now().UTC().Add(attemptsTTL)
	}
	return create(ref, doc)
}
