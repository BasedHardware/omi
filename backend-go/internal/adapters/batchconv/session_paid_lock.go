package batchconv

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const (
	// plusMonthlySeconds is Plus's transcription allowance in backend/config/plan_catalog.json,
	// the only finite one among the paid plans.
	plusMonthlySeconds = 90000
	usagePage          = 501
)

// paidLockOpens reports whether the lock this upload arrived with ends with these words: its
// owner has a running paid plan now, with hours left where the plan has a limit. It is
// paid_lock_recovery.eligible in the Python backend, read in the transaction that saves the words.
// It changes no allowance and releases no audio. A live row's lock is not the upload's.
//
// A failed read fails the transaction, so the outbox saves the words later. A plan or usage that
// does not parse keeps the lock: the next flush asks again, and so does opening the conversation.
func (s SessionWriter) paidLockOpens(tx *docstore.Tx, row session.Session, stored map[string]any) (bool, error) {
	if !row.Metadata.Locked || row.Live || !truthy(stored["is_locked"]) || truthy(stored["processing_deferred"]) ||
		value[int64](stored, "sync_batch_session_revision") >= row.Revision {
		return false, nil
	}
	ref, err := docstore.Doc("users", row.UID)
	if err != nil {
		return false, err
	}
	var user map[string]any
	if _, err = s.read(tx, "flush", ref, &user); err != nil {
		return false, err
	}
	plan, known := paidPlan(user, s.Clock.Now())
	if !known {
		s.count("flush", "paid_lock_unreadable", 1)
	}
	if plan == "" {
		return false, nil
	}
	if plan != "plus" {
		return true, nil
	}
	return s.plusHoursLeft(tx, ref)
}

// paidPlan names the paid plan that runs at now, or nothing. known is false for a stored plan
// that does not parse.
func paidPlan(user map[string]any, now time.Time) (plan string, known bool) {
	sub, err := rules.ParseSubscription(user, false)
	if err == nil {
		plan, err = sub.ValidPlan(now, nil)
	}
	if err != nil || !sub.Active || rules.PhoneProfile(plan) != "paid" {
		return "", err == nil
	}
	return plan, true
}

// plusHoursLeft adds up this UTC month's hourly usage, as Python does when it has no month total.
func (s SessionWriter) plusHoursLeft(tx *docstore.Tx, user docstore.Ref) (bool, error) {
	now := s.Clock.Now().UTC()
	page := docstore.GroupScan{Collection: "hourly_usage", Limit: usagePage, Fields: []string{"transcription_seconds"},
		Filters: []docstore.Filter{
			{Field: "year", Operator: "==", Value: now.Year()},
			{Field: "month", Operator: "==", Value: int(now.Month())},
		}}
	var used int64
	for {
		rows, err := s.scan(tx, "flush", user, page)
		if err != nil {
			return false, err
		}
		for _, hour := range rows {
			seconds, known := hour.Fields["transcription_seconds"].(int64)
			if raw, set := hour.Fields["transcription_seconds"]; set && raw != nil && (!known || seconds < 0) {
				s.count("flush", "paid_lock_unreadable", 1)
				return false, nil
			}
			used += seconds
		}
		if used >= plusMonthlySeconds || len(rows) < usagePage {
			return used < plusMonthlySeconds, nil
		}
		page.AfterPath = rows[len(rows)-1].Path
	}
}
