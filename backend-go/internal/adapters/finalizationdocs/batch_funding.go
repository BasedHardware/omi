package finalizationdocs

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Permission to read a bound result is separate from permission to spend.
func batchCloudAllowed(user document) bool {
	return user["private_cloud_sync_enabled"] == true && user["data_protection_level"] == "standard" && user["byok"] == nil
}

// Python's _funding_facts returns paid before loading usage or support
// credits ONLY for a plan with an unlimited transcription allocation.
// Leave finite plans, promotions, grace, trial and backlog consent to Python.
func batchFunded(user document, now time.Time) bool {
	if !batchCloudAllowed(user) || user["subscription_promo"] != nil || user["stripe_renewal_state"] != nil {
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
func (b batchSnapshot) checkClaim(tx *docstore.Tx, uid string, w finalization.BatchWake, evidence batchSnapshot, now time.Time, cached bool) error {
	if b.reserved(w) != evidence.reserved(w) {
		return finalization.ErrSourceChanged
	}
	if b.generation != evidence.generation {
		return b.unsupported(w, now)
	}
	if cached {
		if !b.reserved(w) || !b.version.Equal(evidence.version) || b.row["go_batch_notes_key"] != evidence.row["go_batch_notes_key"] {
			return finalization.ErrSourceChanged
		}
		return nil
	}
	return b.checkContext(tx, uid, w, now)
}

func (b batchSnapshot) checkContext(tx *docstore.Tx, uid string, w finalization.BatchWake, now time.Time) error {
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
	if b.source["has_photos"] == nil {
		src, err := docstore.Doc("users", uid, "conversations", field[string](b.row, "conversation_id"))
		if err != nil {
			return err
		}
		found, err := tx.HasChildren(src, "photos")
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
		if err == nil && !b.reserved(w) {
			return nil
		}
		if err == nil {
			b, err = b.loadSource(tx, in.Ref)
		}
		return b.admit(w, in.JobID, now, b.reserved(w), err)
	})
	return b, err
}

func (b batchSnapshot) operation(ref finalization.Ref, w finalization.BatchWake) string {
	job := finalization.JobID(ref, w.Revision)
	return finalization.NotesV2OperationID(queue.OperationID(job, "session:"+w.Session), field[int64](b.source, "sync_content_revision"))
}

// Recover a committed response before consulting mutable prompt preferences.
// A miss must reprove the full profile and reproduce the original digest.
func (b batchSnapshot) resolveTurn(ctx context.Context, g queue.Guarded, in finalization.Intent, w finalization.BatchWake, lookup BatchLookup, resolve BatchResolve, now time.Time) (string, string, error) {
	if b.reserved(w) {
		op := b.operation(in.Ref, w)
		if b.row["go_batch_notes_key"] != op || field[string](b.row, "go_batch_notes_hash") == "" {
			return "", "", finalization.ErrSourceChanged
		}
		text, err := lookup(ctx, g, op)
		if err == nil && text != "" {
			return "", text, nil
		}
		if err == nil {
			return "", "", finalization.ErrInvalid
		}
		if !errors.Is(err, finalization.ErrCompletionAbsent) {
			return "", "", err
		}
		if !batchFunded(b.user, now) {
			return "", "", finalization.ErrSourceChanged
		}
	}
	owner, err := resolve(ctx, g, in.Ref)
	if ctx.Err() != nil {
		return "", "", ctx.Err()
	}
	if err != nil && b.reserved(w) && !errors.Is(err, ErrUnsupported) {
		return "", "", err
	}
	if err != nil || owner == "" {
		return "", "", b.unsupported(w, now)
	}
	return owner, "", nil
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
