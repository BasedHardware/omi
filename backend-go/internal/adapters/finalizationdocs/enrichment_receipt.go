package finalizationdocs

import (
	"context"
	"crypto/sha256"
	"fmt"
	"math"
	"net/url"
	"strings"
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
	// SettleAfter is the producer's configured trailing window. Without it,
	// a superseded delivery stays with the original consumer.
	SettleAfter time.Duration
	// Effects is present only for already authorized lazy processing.
	Effects *DeferredEffects
}

// DeferredEffects contains the language and trusted effects queue binding
// from the caller, independent of any model-generated action fields.
type DeferredEffects struct {
	Language, Queue, Handler, Audience, InvokerSA string
	// A positive revision requests eager sync effects through the existing effects consumer.
	EagerRevision int64
}

// SessionWake is a post-commit delivery hint for the existing named-task sender.
// The Firestore row remains the authority if enqueue fails.
type SessionWake struct {
	DocumentID, Token string
	Due               time.Time
}

// SettleSessionSummary atomically records delivery, retains any newer
// obligation, and hands lazy effects to the existing Python outbox.
func (s Store) SettleSessionSummary(ctx context.Context, g queue.Guarded, d SessionDelivery) ([]SessionWake, error) {
	if err := g.Err(); err != nil {
		return nil, err
	}
	if d.Ref.Owner == "" || d.Ref.ID == "" || d.SessionID == "" || d.LeaseToken == "" || d.Version <= 0 || g.Tenant() != d.Ref.Owner {
		return nil, finalization.ErrInvalid
	}
	ref, err := heldWakeRef(d.Ref)
	if err != nil {
		return nil, err
	}
	now := s.Clock.Now().UTC().Truncate(time.Microsecond)
	var wakes []SessionWake
	err = s.Docs.Fenced(ctx, g, d.Ref.Owner, func(tx *docstore.Tx) error {
		wakes = nil
		var row document
		found, readErr := tx.Get(ref, &row)
		if readErr != nil {
			return readErr
		}
		version, checkErr := d.checkLease(row, found)
		if checkErr != nil {
			return checkErr
		}
		patch := summaryReceipt(row, d, now)
		if version > d.Version {
			wake, makeErr := d.rearm(&patch, now)
			if makeErr != nil {
				return makeErr
			}
			wakes = append(wakes, wake)
		}
		if d.Effects != nil {
			wake, stageErr := d.Effects.stage(tx, d.Ref, now)
			if stageErr != nil {
				return stageErr
			}
			wakes = append(wakes, wake)
		}
		return tx.Update(ref, patch)
	})
	if err != nil {
		return nil, err
	}
	return wakes, nil
}

func (d SessionDelivery) checkLease(row document, found bool) (int64, error) {
	version := field[int64](row, "version")
	if !found || row["dormant"] != false || row["owner"] != d.LeaseToken || row["uid"] != d.Ref.Owner ||
		row["conversation_id"] != d.Ref.ID || version < d.Version || row["go_session_summary"] != d.SessionID {
		return 0, finalization.ErrStale
	}
	if !ordinarySessionSummary(row) {
		return 0, ErrUnsupported
	}
	return version, nil
}

func (d SessionDelivery) rearm(patch *document, now time.Time) (SessionWake, error) {
	if d.SettleAfter < time.Second || d.SettleAfter > 24*time.Hour {
		return SessionWake{}, finalization.ErrStale
	}
	wake, err := newSessionWake(d.Ref, now.Add(d.SettleAfter))
	if err != nil {
		return SessionWake{}, err
	}
	due := unix(wake.Due)
	*patch = document{"summary_seen": true, "summary_seen_by": d.LeaseToken, "owner": nil, "lease_until": int64(0),
		"first_pending_at": unix(now), "summary_expected_revision": nil, "summary_repair": false,
		"task_token": wake.Token, "task_due_at": due, "due_at": due}
	return wake, nil
}

func summaryReceipt(row document, d SessionDelivery, now time.Time) document {
	// An omitted key in Python's update preserves summary_seen_by. Only
	// wake_check_after is explicitly deleted.
	patch := document{
		"summary_seen": true, "summary_seen_by": d.LeaseToken, "dormant": true, "lease_until": int64(0),
		"due_at": nil, "uid": nil, "conversation_id": nil, "language": nil, "dispatch": nil,
		"summary_repair": false, "summary_expected_revision": nil, "expires_at": now.Add(30 * 24 * time.Hour),
		"receipt_owner_key": fmt.Sprintf("%x", sha256.Sum256([]byte("enrichment-receipt-owner\x00"+d.Ref.Owner))),
	}
	if _, present := row["wake_check_after"]; present {
		patch["wake_check_after"] = docstore.DeleteField
	}
	return patch
}

func newSessionWake(ref finalization.Ref, due time.Time) (SessionWake, error) {
	token, err := newUUID()
	if err != nil {
		return SessionWake{}, err
	}
	key := fmt.Sprintf("%x", sha256.Sum256([]byte(ref.Owner+"\x00"+ref.ID)))
	return SessionWake{DocumentID: key, Token: strings.ReplaceAll(token, "-", ""), Due: due}, nil
}

func (e DeferredEffects) stage(tx *docstore.Tx, ref finalization.Ref, now time.Time) (SessionWake, error) {
	u, parseErr := url.Parse(e.Handler)
	if parseErr != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil || u.RawQuery != "" || u.Fragment != "" || e.Language == "" || e.Queue == "" || e.InvokerSA == "" || e.Handler != e.Audience ||
		u.EscapedPath() != "/v2/enrichment/run" {
		return SessionWake{}, ErrUnsupported
	}
	target := ref
	target.ID += "\x00effects"
	dueAt := now.Add(3540 * time.Second)
	if e.EagerRevision > 0 {
		dueAt = now
	}
	wake, err := newSessionWake(target, dueAt)
	if err != nil {
		return SessionWake{}, err
	}
	path, err := docstore.Doc(enrichment, wake.DocumentID)
	if err != nil {
		return SessionWake{}, err
	}
	var current document
	present, err := tx.Get(path, &current)
	if err != nil {
		return SessionWake{}, err
	}
	version, ok := current["version"].(int64)
	if present && (!ok || version <= 0 || version == math.MaxInt64 || current["uid"] != ref.Owner ||
		current["conversation_id"] != ref.ID || current["effects_only"] != true) {
		return SessionWake{}, ErrUnsupported
	}
	due := unix(wake.Due)
	patch := document{"uid": ref.Owner, "conversation_id": ref.ID, "document_id": wake.DocumentID,
		"language": e.Language, "effects_only": true, "summary_lane": "batch", "deferred_reason": nil, "immediate": e.EagerRevision > 0,
		"task_token": wake.Token, "due_at": due, "task_due_at": due, "version": version + 1,
		"dispatch": document{"queue": e.Queue, "handler": e.Handler, "audience": e.Audience, "invoker_sa": e.InvokerSA}}
	if e.EagerRevision > 0 {
		if current["dormant"] == true || current["age_gate_parked"] == true || current["finalization_owner_parked"] == true {
			return SessionWake{}, ErrUnsupported
		}
		patch["go_eager_version"] = version + 1
		patch["go_eager_revision"] = e.EagerRevision
	}
	return wake, tx.Merge(path, patch)
}

func ordinarySessionSummary(row document) bool {
	if row["summary_lane"] != "batch" || row["effects_only"] != false || row["summary_repair"] != false ||
		row["first_week_summary"] != nil || row["first_week_forced_policy"] != nil ||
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
