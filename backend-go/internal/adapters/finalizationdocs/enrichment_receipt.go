package finalizationdocs

import (
	"context"
	"crypto/sha256"
	"fmt"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// SessionDelivery identifies an already delivered first summary. The outbox
// lease and version come from the claim, never from a post-delivery reread.
// A task token is only a wake and may rotate under the active lease.
type SessionDelivery struct {
	Ref        finalization.Ref
	SessionID  string
	LeaseToken string
	Version    int64
}

// SettleSessionSummary combines record_summary and ack for one unchanged
// ordinary batch obligation after successful delivery. No caller is enabled.
// A superseding version still needs Python's rearm path. Never acknowledge
// that wake, a held obligation, or a lost lease as a successful settlement.
func (s Store) SettleSessionSummary(ctx context.Context, g queue.Guarded, d SessionDelivery) error {
	if err := g.Err(); err != nil {
		return err
	}
	if d.Ref.Owner == "" || d.Ref.ID == "" || d.SessionID == "" || d.LeaseToken == "" || d.Version <= 0 || g.Tenant() != d.Ref.Owner {
		return finalization.ErrInvalid
	}
	ref, err := heldWakeRef(d.Ref)
	if err != nil {
		return err
	}
	now := s.Clock.Now().UTC().Truncate(time.Microsecond)
	return s.Docs.Fenced(ctx, g, d.Ref.Owner, func(tx *docstore.Tx) error {
		var row document
		found, err := tx.Get(ref, &row)
		if err != nil {
			return err
		}
		if !found || row["dormant"] != false || row["owner"] != d.LeaseToken || row["uid"] != d.Ref.Owner ||
			row["conversation_id"] != d.Ref.ID || row["version"] != d.Version || row["go_session_summary"] != d.SessionID {
			return finalization.ErrStale
		}
		if !ordinaryFirstSummary(row) {
			return ErrUnsupported
		}
		// Python updates in place. summary_seen_by survives ack, while the
		// detached receipt explicitly drops its wake throttle and PII binding.
		patch := document{
			"summary_seen": true, "summary_seen_by": d.LeaseToken, "dormant": true, "lease_until": int64(0),
			"due_at": nil, "uid": nil, "conversation_id": nil, "language": nil, "dispatch": nil,
			"summary_repair": false, "summary_expected_revision": nil, "expires_at": now.Add(30 * 24 * time.Hour),
			"receipt_owner_key": fmt.Sprintf("%x", sha256.Sum256([]byte("enrichment-receipt-owner\x00"+d.Ref.Owner))),
		}
		if _, present := row["wake_check_after"]; present {
			patch["wake_check_after"] = docstore.DeleteField
		}
		return tx.Update(ref, patch)
	})
}

func ordinaryFirstSummary(row document) bool {
	if row["summary_lane"] != "batch" || row["effects_only"] != false || row["summary_repair"] != false ||
		row["summary_seen"] == true || row["first_week_summary"] != nil || row["first_week_forced_policy"] != nil ||
		row["record_notes_producers"] != nil || row["summary_blocked_reason"] != nil || row["deferred_reason"] != nil {
		return false
	}
	for _, key := range []string{"sync_hold", "merge_hold", "age_gate_parked", "finalization_owner_parked", "sync_hold_requested"} {
		if row[key] != nil && row[key] != false {
			return false
		}
	}
	policy := field[map[string]any](row, "first_summary_policy")
	return row["first_summary_policy"] == nil || policy["first_summary_enabled"] == true
}
