package userstailstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// AccountActions is the isolated composition for recovery and task replay.
type AccountActions struct {
	Store
	GraceDays                                      int
	CancelBilling, RevokeTokens, DeleteCredentials func(context.Context, apix.Call) error
	Enqueue                                        func(context.Context, apix.Call, string) error
}

const graceStatus = "pending_deletion"

func (a AccountActions) immediate(ctx context.Context, c apix.Call) error {
	return errors.Join(a.CancelBilling(ctx, c), a.RevokeTokens(ctx, c), a.DeleteCredentials(ctx, c))
}

func (a AccountActions) receipt(ctx context.Context, c apix.Call, id string) error {
	return a.Docs.ChangeDeletion(ctx, c, func(s docstore.DeletionState) (doc, doc, error) {
		d := s.Marker
		if d["wipe_status"] == "cancelled" {
			return nil, nil, nil
		}
		if d["wipe_status"] != graceStatus || d["wipe_job_id"] != id {
			return nil, nil, errSuperseded
		}
		now := a.Clock.Now()
		d["grace_actions_complete"] = true
		d["billing_cancelled_at"], d["sessions_revoked_at"], d["grace_actions_completed_at"] = now, now, now
		return d, nil, nil
	})
}

// Restore leaves cancellation to the account-authority writer until recovery
// can update the marker, epoch and operation receipt in one transaction.
func (a AccountActions) Restore(ctx context.Context, c apix.Call) (string, error) {
	row, err := a.Docs.ReadDeletionMarker(ctx, c.Tenant())
	if err != nil {
		return "", err
	}
	if row["wipe_status"] != graceStatus {
		return "not_pending", nil
	}
	if row["grace_actions_complete"] != true {
		if err = a.immediate(ctx, c); err != nil {
			return "", err
		}
		if err = a.receipt(ctx, c, field[string](row, "wipe_job_id")); err != nil && !errors.Is(err, errSuperseded) {
			return "", err
		}
	}
	var result string
	err = a.Docs.ChangeDeletion(ctx, c, func(s docstore.DeletionState) (doc, doc, error) {
		switch {
		case s.Marker["wipe_status"] != graceStatus:
			result = "not_pending"
		case s.Marker["grace_actions_complete"] != true:
			result = "actions_incomplete"
		case !field[time.Time](s.Marker, "wipe_due_at").After(a.Clock.Now()):
			result = "window_expired"
		default:
			return nil, nil, errUnsupported
		}
		return nil, nil, nil
	})
	return result, err
}

func (a AccountActions) admission(ctx context.Context, c apix.Call, req userstail.DeleteRequest) error {
	row, err := a.Docs.ReadDeletionMarker(ctx, c.Tenant())
	if err != nil {
		return userstail.Refuse(503, doc{"code": "account_deletion_state_unavailable", "retryable": true})
	}
	status := strings.TrimSpace(field[string](row, "wipe_status"))
	if row == nil || status == "cancelled" || status == "billing_failed" || status == graceStatus && req.EraseNow {
		return nil
	}
	code := "account_deletion_in_progress"
	if status == graceStatus {
		code = "account_pending_deletion"
	}
	if status == "" {
		status = "__invalid_account_deletion_status__"
	}
	return userstail.Refuse(403, doc{"code": code, "status": status, "retryable": false})
}

var errAdmissionHold = errors.New("account gate busy")

// Start persists the intent before billing, revocation and task acceleration.
func (a AccountActions) Start(ctx context.Context, c apix.Call, req userstail.DeleteRequest) (time.Time, error) {
	if err := a.admission(ctx, c, req); err != nil {
		return time.Time{}, err
	}
	failure := userstail.Refuse(500, "Could not delete account. Please try again.")
	var due *time.Time
	if req.Grace && !req.EraseNow && a.GraceDays > 0 {
		at := a.Clock.Now().UTC().AddDate(0, 0, a.GraceDays)
		due = &at
	}
	id, claimed, err := a.intent(ctx, c, due)
	if errors.Is(err, errAdmissionHold) {
		busy := userstail.Refuse(503, "account_gate_busy")
		busy.Header = map[string]string{"Retry-After": "2"}
		return time.Time{}, busy
	}
	if err != nil || id == "" {
		return time.Time{}, failure
	}
	a.feedback(ctx, c, id, req)
	if !claimed {
		return time.Time{}, nil
	}
	if err = a.immediate(ctx, c); err != nil {
		return time.Time{}, failure
	}
	if due == nil {
		if enqueueErr := a.Enqueue(ctx, c, id); enqueueErr != nil {
			slog.WarnContext(ctx, "deletion dispatch deferred")
		}
		return time.Time{}, nil
	}
	if err = a.receipt(ctx, c, id); err != nil {
		return time.Time{}, failure
	}
	row, err := a.Docs.ReadDeletionMarker(ctx, c.Tenant())
	if err != nil {
		return time.Time{}, failure
	}
	if row["wipe_status"] != graceStatus {
		return time.Time{}, nil
	}
	at := field[time.Time](row, "wipe_due_at")
	return at, nil
}

func (a AccountActions) intent(ctx context.Context, c apix.Call, due *time.Time) (string, bool, error) {
	var err error
	for i := range 3 {
		if i > 0 {
			select {
			case <-ctx.Done():
				return "", false, ctx.Err()
			case <-a.Clock.After(time.Duration(i) * 500 * time.Millisecond):
			}
		}
		var id string
		var claimed bool
		id, claimed, err = a.createIntent(ctx, c, due)
		if err == nil || errors.Is(err, errAdmissionHold) || errors.Is(err, docstore.ErrOwnerDeleting) {
			return id, claimed, err
		}
	}
	return "", false, err
}

func (a AccountActions) createIntent(ctx context.Context, c apix.Call, due *time.Time) (string, bool, error) {
	uid := c.Tenant()
	marker, err := docstore.Doc(docstore.MarkerCollection, uid)
	if err != nil {
		return "", false, err
	}
	hold, err := docstore.Doc("legal_holds", uid)
	if err != nil {
		return "", false, err
	}
	generated := a.SessionID()
	id, claimed := "", false
	err = a.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		var h, row doc
		if _, e := tx.Get(hold, &h); e != nil {
			return e
		}
		if checkHold(h) != nil {
			return errAdmissionHold
		}
		if _, e := tx.Get(marker, &row); e != nil {
			return e
		}
		if row["wipe_status"] == "billing_failed" && due != nil {
			id, claimed = field[string](row, "wipe_job_id"), false
			return nil
		}
		id, claimed = generated, true
		now := a.Clock.Now()
		fields := doc{"wipe_status": "pending", "wipe_job_id": id, "wipe_intent_at": now, "wipe_queued_at": now}
		op := "wipe-intent:"
		if due != nil {
			op = "wipe-grace:"
			fields["uid"], fields["wipe_status"], fields["wipe_due_at"] = uid, graceStatus, *due
			fields["wipe_requested_erase_now"], fields["grace_actions_complete"] = false, false
			fields["grace_actions_failed_attempts"], fields["grace_actions_last_failed_at"], fields["grace_actions_overdue"] = 0, nil, false
		}
		return writeIntent(tx, marker, uid, op+id, row, fields, now)
	})
	return id, claimed, err
}

func writeIntent(tx *docstore.Tx, marker docstore.Ref, uid, op string, row, patch doc, now time.Time) error {
	key := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
	digest := fmt.Sprintf("%x", sha256.Sum256([]byte(docstore.MarkerCollection+"/"+op)))
	owner, err := docstore.Doc("batch_pipeline_privacy", key)
	if err != nil {
		return err
	}
	head, err := docstore.Doc("batch_pipeline_privacy", key, "account_authority", "head")
	if err != nil {
		return err
	}
	receipt, err := docstore.Doc("batch_pipeline_privacy", key, "account_operations", digest)
	if err != nil {
		return err
	}
	var previous, state, replay doc
	for ref, dst := range map[docstore.Ref]*doc{owner: &previous, head: &state, receipt: &replay} {
		if _, err = tx.Get(ref, dst); err != nil {
			return err
		}
	}
	if replay != nil {
		return errSuperseded
	}
	epoch, err := nextEpoch(previous, state)
	if err != nil {
		return err
	}
	if err = tx.Merge(marker, patch); err != nil {
		return err
	}
	projection := doc{"account_epoch": epoch, "go_owner_key": key, "go_deletion_refused": true, "go_deleting": patch["wipe_status"] == "pending" || row["wipe_auth_deleted_at"] != nil, "go_revision": docstore.ServerTimestamp}
	if previous == nil {
		projection["blocked"], projection["purging"], projection["generation"] = false, false, 0
		err = tx.Create(owner, projection)
	} else {
		err = tx.Update(owner, projection)
	}
	if err != nil {
		return err
	}
	if err = tx.Merge(head, doc{"account_epoch": epoch}); err != nil {
		return err
	}
	return tx.Create(receipt, doc{"account_epoch": epoch, "purge_generation": nil, "expires_at": now.Add(90 * 24 * time.Hour)})
}

func nextEpoch(owner, head doc) (int64, error) {
	var high int64
	for _, item := range []struct {
		d doc
		k string
	}{{owner, "generation"}, {owner, "account_epoch"}, {head, "account_epoch"}} {
		if v, ok := item.d[item.k]; ok {
			n, ok := v.(int64)
			if !ok || n < 0 || n == 1<<63-1 {
				return 0, errUnsupported
			}
			high = max(high, n)
		}
	}
	return high + 1, nil
}

func (a AccountActions) feedback(ctx context.Context, c apix.Call, id string, req userstail.DeleteRequest) {
	if req.Reason != "" || req.Details != "" {
		uid := c.Tenant()
		if feedbackErr := a.Docs.ChangeDeletion(ctx, c, func(s docstore.DeletionState) (doc, doc, error) {
			if s.Marker["wipe_job_id"] != id || s.Marker["wipe_status"] == "completed" {
				return nil, nil, nil
			}
			s.Marker["uid"], s.Marker["timestamp"] = uid, a.Clock.Now()
			s.Marker["reason"], s.Marker["reason_details"] = req.Reason, req.Details
			return s.Marker, nil, nil
		}); feedbackErr != nil {
			slog.WarnContext(ctx, "deletion feedback unavailable")
		}
	}
}
