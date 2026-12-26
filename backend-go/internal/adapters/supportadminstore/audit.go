package supportadminstore

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// PinnedAuditDocuments commits to the explicitly supplied, pinned audit
// database. UpdateExisting never recreates a missing document.
type PinnedAuditDocuments interface {
	Create(context.Context, string, string, map[string]any) error
	UpdateExisting(context.Context, string, string, map[string]any) error
}

// AuditStore writes operator and compatibility audit records without digests.
type AuditStore struct {
	pinned PinnedAuditDocuments
	clock  clock.Clock
	nextID func(time.Time) (string, error)
}

// NewAudit requires a pinned writer; a directory resolver is never involved.
func NewAudit(pinned PinnedAuditDocuments, c clock.Clock) (*AuditStore, error) {
	if pinned == nil || c == nil {
		return nil, errors.New("supportadmin: pinned audit authority is required")
	}
	return &AuditStore{pinned: pinned, clock: c, nextID: actionID}, nil
}

// Start durably creates a single audit record before any target work.
func (s *AuditStore) Start(ctx context.Context, call apix.Call, start supportadmin.AuditStart) (string, error) {
	if err := call.Err(); err != nil {
		return "", err
	}
	now := s.clock.Now().UTC()
	id, err := s.nextID(now)
	if err != nil {
		return "", err
	}
	operator := start.Operator
	row := map[string]any{
		"schema_version": "support_action.v1", "ticket": auditText(operator.Ticket), "actor": auditText(operator.Actor),
		"agent": "support-admin", "principal": auditText(operator.Principal), "reason": auditText(operator.Reason),
		"mechanism": operator.Mechanism, "actor_verified": operator.ActorVerified,
		"command": start.Attributes.Route, "apply": false, "outcome": "started", "started_at": now,
		"attributes": auditAttributes(start.Attributes),
	}
	if target := auditText(start.Target.String()); target != "" {
		row["target_uid"] = target
	}
	if err := s.pinned.Create(ctx, "support_actions", id, row); err != nil {
		return "", err
	}
	return id, nil
}

// Finish records only the response status and the resolved target.
func (s *AuditStore) Finish(ctx context.Context, call apix.Call, id string, finish supportadmin.AuditFinish) error {
	if err := call.Err(); err != nil {
		return err
	}
	outcome := "succeeded"
	if finish.Status >= 400 {
		outcome = "failed"
	}
	row := map[string]any{"outcome": outcome, "summary": map[string]any{"status": finish.Status}, "finished_at": s.clock.Now().UTC()}
	if target := auditText(finish.Target.String()); target != "" {
		row["target_uid"] = target
	}
	return s.pinned.UpdateExisting(ctx, "support_actions", id, row)
}

// Legacy keeps the compatibility row on the pinned writer.
func (s *AuditStore) Legacy(ctx context.Context, call apix.Call, audit supportadmin.LegacyAudit) error {
	if err := call.Err(); err != nil {
		return err
	}
	now := s.clock.Now().UTC()
	id, err := s.nextID(now)
	if err != nil {
		return err
	}
	row := map[string]any{"actor_uid": auditText(audit.ActorUID), "action": audit.Action,
		"target_uid": auditText(audit.Target.String()), "at": now}
	if audit.Action == "trace" {
		row["window_from"], row["window_to"] = audit.From, audit.To
	}
	return s.pinned.Create(ctx, "support_audit_log", id, row)
}

func actionID(now time.Time) (string, error) {
	var random [16]byte
	if _, err := rand.Read(random[:]); err != nil {
		return "", err
	}
	return now.Format("20060102T150405Z") + "-" + hex.EncodeToString(random[:]), nil
}

func auditText(value string) string {
	if strings.Contains(value, "@") {
		return ""
	}
	return value
}

func auditAttributes(value supportadmin.Attributes) map[string]any {
	out := map[string]any{"route": value.Route}
	for key, candidate := range map[string]string{
		"target_source": value.TargetSource, "stage": value.Stage, "report_date": value.ReportDate, "window": value.Window,
		"case_ref": value.CaseRef, "event_id": value.EventID, "ticket_id": value.TicketID,
	} {
		if clean := auditText(candidate); clean != "" {
			out[key] = clean
		}
	}
	if !value.WindowFrom.IsZero() {
		out["window_from"], out["window_to"] = value.WindowFrom, value.WindowTo
	}
	return out
}
