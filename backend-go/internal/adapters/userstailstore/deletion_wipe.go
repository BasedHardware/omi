package userstailstore

import (
	"context"
	"errors"
	"log/slog"
	"path"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func releasedHold(d doc) bool {
	return d["wipe_hold_retry_requested"] == true || d["wipe_hold_had_approval"] == false && field[doc](d, "operational_hold_release_approval")["issuer"] == "reviewed_operator"
}

// Wipe resolves an opaque delivery before competing for the sync-job run lock.
func (a AccountActions) Wipe(ctx context.Context, c apix.Call, id string) (string, error) {
	if c.Principal().Class != apix.AuthInternalOIDC || c.Err() != nil {
		return "", errUnsupported
	}
	rows, err := a.Docs.ScanCollection(ctx, docstore.GroupScan{Collection: docstore.MarkerCollection, Limit: 2,
		Filters: []docstore.Filter{{Field: "wipe_job_id", Operator: "==", Value: id}},
		Fields:  []string{"wipe_status", "wipe_hold_retry_requested", "wipe_hold_had_approval", "operational_hold_release_approval", "go_queue_erase_armed_at"}})
	if err != nil {
		return "", err
	}
	switch len(rows) {
	case 0:
		return "missing", nil
	case 1:
	default:
		return "ambiguous", nil
	}
	row := rows[0].Fields
	switch row["wipe_status"] {
	case "completed":
		return "completed", nil
	case "cancelled":
		return "not_actionable", nil
	case "blocked_operational_hold":
		if !releasedHold(row) {
			return "not_actionable", nil
		}
	}
	uid := path.Base(rows[0].Path)
	lease := 30 * time.Minute
	armed := row["go_queue_erase_armed_at"] != nil
	if armed {
		lease = 3 * time.Minute
	}
	token := a.SessionID()
	key := "sync_job_lock:account-deletion:" + uid
	acquired, err := a.Redis.SetNX(ctx, key, token, lease)
	if err != nil {
		return "", err
	}
	if !acquired {
		return "locked", nil
	}
	defer func() {
		if ctx.Err() == nil {
			if _, e := a.Redis.Do(ctx, "EVAL", "if redis.call('get',KEYS[1]) == ARGV[1] then return redis.call('del',KEYS[1]) end return 0", "1", key, token); e != nil {
				slog.WarnContext(ctx, "wipe lock release deferred")
			}
		}
	}()
	var status string
	err = a.Docs.ChangeDeletion(ctx, purgeOwner{uid, ctx.Err}, func(s docstore.DeletionState) (doc, doc, error) {
		status = wipeEligibility(s, id, armed, a.Clock.Now())
		if status == "" {
			return nil, nil, errUnsupported
		}
		return nil, nil, nil
	})
	return status, err
}

// An actionable job needs the complete wipe executor. Never take a partial claim.
func wipeEligibility(s docstore.DeletionState, id string, armed bool, now time.Time) string {
	d := s.Marker
	if d == nil {
		return "missing"
	}
	if armed && d["wipe_job_id"] != id {
		return "not_actionable"
	}
	switch d["wipe_status"] {
	case "completed":
		return "acked"
	case "cancelled", "deleting_auth":
		return "not_actionable"
	case "failed":
		if d["wipe_blocked_class"] == "LegalHoldActive" && d["wipe_blocked_at"] != nil && d["wipe_failed_at"] == d["wipe_blocked_at"] {
			if err := checkHold(s.Hold); errors.Is(err, errHeld) {
				return "not_actionable"
			} else if err != nil {
				return ""
			}
		}
	case "pending_deletion":
		due := field[time.Time](d, "wipe_due_at")
		if d["grace_actions_complete"] != true || due.IsZero() || due.After(now) {
			return "not_actionable"
		}
	case "running":
		if runningWipe(d, now) {
			return "running"
		}
	case "blocked_operational_hold":
		if !releasedHold(d) {
			return "not_actionable"
		}
	case "pending", "retrying", "billing_failed":
	default:
		return "not_actionable"
	}
	if !armed && d["go_queue_erase_armed_at"] != nil {
		return "retry"
	}
	return ""
}

func runningWipe(d doc, now time.Time) bool {
	window := 45 * time.Minute
	if d["go_queue_erase_armed_at"] != nil && d["go_queue_erase_receipt_at"] == nil {
		window = 4 * time.Minute
	}
	return !field[time.Time](d, "wipe_running_at").Before(now.Add(-window))
}
