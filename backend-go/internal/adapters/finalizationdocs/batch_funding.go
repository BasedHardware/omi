package finalizationdocs

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Python's _funding_facts returns paid before loading usage or support
// credits ONLY for a plan with an unlimited transcription allocation.
// Leave finite plans, promotions, grace, trial and backlog consent to Python.
func batchFunded(user document, now time.Time) bool {
	if user["private_cloud_sync_enabled"] != true || user["data_protection_level"] != "standard" ||
		user["byok"] != nil || user["subscription_promo"] != nil || user["stripe_renewal_state"] != nil {
		return false
	}
	// Validate all stored metadata just as Python's strict Subscription
	// reader does. Do not accept implicit status, plan aliases or expiry.
	raw := field[map[string]any](user, "subscription")
	end, ok := raw["current_period_end"].(int64)
	if !ok || raw["status"] != "active" || raw["plan"] != "unlimited_v2" || !time.Unix(end, 0).After(now) {
		return false
	}
	sub, err := rules.ParseSubscription(user, true)
	if err != nil || sub.CancelAtPeriodEnd {
		return false
	}
	plan, err := sub.ValidPlan(now, nil)
	return err == nil && plan == "unlimited_v2"
}

// A missing contextual record is evidence only after a successful read.
// The mobile one-shot profile needs no meeting, speaker, task or spelling
// resolution when these collections are empty. Never page or decode them.
func (b batchSnapshot) checkEvidence(tx *docstore.Tx, uid string, w finalization.BatchWake, evidence batchSnapshot, now time.Time) error {
	if b.generation != evidence.generation {
		return b.unsupported(w, now)
	}
	root, err := docstore.Doc("users", uid)
	if err != nil {
		return err
	}
	for _, collection := range []string{"meetings", "integrations", "screen_activity", "people", "action_items", "dream_vocabulary"} {
		found, err := tx.HasChildren(root, collection)
		if err != nil {
			return err
		}
		if found {
			return b.unsupported(w, now)
		}
	}
	return nil
}

func (b batchSnapshot) unsupported(w finalization.BatchWake, now time.Time) error {
	if b.reserved(w) {
		return finalization.ErrSourceChanged
	}
	return b.handback(now)
}

// Fence before reading preferences or Firebase identity. Neither network
// operation is replayed by a Firestore transaction retry.
func (s Store) batchEvidence(ctx context.Context, g queue.Guarded, in finalization.Intent, w finalization.BatchWake, admit bool) (batchSnapshot, error) {
	var b batchSnapshot
	err := s.Docs.FencedRead(ctx, g, in.Ref.Owner, func(tx *docstore.Tx) error {
		now := s.Clock.Now().UTC()
		var err error
		b, err = readBatchAuthority(tx, in.Ref, w, now, admit)
		if err != nil {
			return b.admit(w, in.JobID, now, b.reserved(w), err)
		}
		return nil
	})
	return b, err
}

// CheckBatchPayment runs immediately before every POST, including a recovery
// miss. A revoked reservation stays keyed. Never send it through Python.
func (s Store) CheckBatchPayment(ctx context.Context, g queue.Guarded, l BatchLease) error {
	d := l.Delivery
	if g.Tenant() != d.Ref.Owner || l.claimedAt.IsZero() {
		return finalization.ErrInvalid
	}
	return s.Docs.FencedRead(ctx, g, d.Ref.Owner, func(tx *docstore.Tx) error {
		now := s.Clock.Now().UTC()
		if !l.expires.After(now) {
			return finalization.ErrSourceChanged
		}
		if err := l.recheckAccount(tx, now); err != nil {
			return err
		}
		src, err := conversationRef(d.Ref)
		if err != nil {
			return err
		}
		for _, check := range []struct {
			ref     docstore.Ref
			version time.Time
		}{{l.snapshot.outbox, l.claimedAt}, {src, l.SourceVersion}} {
			var row document
			version, err := tx.GetVersion(check.ref, &row)
			if err != nil {
				return err
			}
			if !version.Equal(check.version) {
				return finalization.ErrSourceChanged
			}
		}
		return nil
	})
}
