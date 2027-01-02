package userstail

import (
	"context"
	"errors"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// AccountReadsPorts serve the owner's account reads. Each port only reads.
type AccountReadsPorts struct {
	Control  ControlReader
	Deletion DeletionReader
	// GraceDays is the configured grace window, 0 when the grace kill switch is off.
	GraceDays int
}

// DeletionReader reads the documents behind the account-deletion warning screen.
type DeletionReader interface {
	Deletion(context.Context, apix.Call) (Deletion, error)
}

// Deletion holds account_deletions/{uid} and the two loss summaries; nil when absent.
// OnHold: the account waits for its deletion and must not be deleted now.
type Deletion struct {
	Marker, Held, Backlog object
	OnHold                bool
}

// AwaitsDeletion reports whether a stored wipe_status stands for a deletion that is still to be finished.
func AwaitsDeletion(status any) bool {
	return status != nil && status != "completed" && status != "cancelled" && status != "billing_failed"
}

// AccountReadsDeclaration lists the account-reads routes and policies with no ports.
func AccountReadsDeclaration() apix.Unit { return accountReads(AccountReadsPorts{}) }

// AccountReadsUnit mounts the account reads the read-only wave serves. Python's build
// floors are all zero, so no floor reaches this unit.
func AccountReadsUnit(p AccountReadsPorts) (apix.Unit, error) {
	if p.Control == nil || p.Deletion == nil {
		return apix.Unit{}, errors.New("userstail: account reads need every port")
	}
	return accountReads(p), nil
}

func accountReads(p AccountReadsPorts) apix.Unit {
	control := func(ctx context.Context, c call, in input) (output, error) {
		return cutover(ctx, c, in, p.Control, nil)
	}
	// The tail's own policies, so the subset cannot drift from the full unit. Each of
	// these patterns is a single GET route in the tail.
	tail := unit(Ports{}, audioRoutes{})
	shared := func(pattern string, fn apix.HandlerFunc) apix.Route {
		r := tail.Routes[slices.IndexFunc(tail.Routes, func(r apix.Route) bool { return r.Pattern == pattern })]
		r.Handle = fn
		return r
	}
	// get_current_user_uid_for_deletion_status opens no deletion fence, so a deleting
	// account still reads its own state. Python's BYOK middleware still validates the path:
	// it is not one of byok.py's recovery paths.
	status := apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateOpen, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainAuth, MaxBodyBytes: apix.BodyNone, Effect: apix.EffectPureRead}
	return apix.Unit{Name: "account-reads", Reasons: tail.Reasons, Routes: []apix.Route{
		shared("/v1/account/cutover/control", control),
		route("GET", "/v1/users/deletion-status", status, func(ctx context.Context, c call, _ input) (output, error) {
			return deletionStatus(ctx, c, p.Deletion, p.GraceDays)
		}),
	}}
}

type lossSummary struct {
	HeldRecordings       int64 `json:"held_recordings"`
	HeldAudioSeconds     int64 `json:"held_audio_seconds"`
	BacklogConversations int64 `json:"backlog_conversations"`
	BacklogSeconds       int64 `json:"backlog_seconds"`
}

type deletionStatusBody struct {
	Status    *string     `json:"status"`
	Pending   bool        `json:"pending_deletion"`
	WipeAt    *string     `json:"wipe_at"`
	GraceDays int         `json:"grace_period_days"`
	Loss      lossSummary `json:"loss_summary"`
}

// deletionStatus is account_deletion.py's account_deletion_status, reads only.
func deletionStatus(ctx context.Context, c call, read DeletionReader, graceDays int) (output, error) {
	d, err := read.Deletion(ctx, c)
	if err != nil {
		return output{}, Refuse(503, "Could not read account deletion status. Please retry.")
	}
	body := deletionStatusBody{GraceDays: graceDays, Loss: lossSummary{
		whole(d.Held["count"]), whole(d.Held["seconds"]), whole(d.Backlog["count"]), whole(d.Backlog["seconds"]),
	}}
	if raw := d.Marker["wipe_status"]; raw != nil {
		// Python's response model refuses a non-string status (500).
		status, ok := raw.(string)
		if !ok {
			return output{}, errors.New("userstail: wipe_status is not a string")
		}
		body.Status, body.Pending = &status, status == "pending_deletion"
		// The owner reads that the deletion can't go ahead now, but not that a hold is the reason.
		if d.OnHold || status == "blocked_operational_hold" {
			body.Status = new("failed")
		}
	}
	if due := d.Marker["wipe_due_at"]; body.Pending && due != nil {
		at, ok := due.(time.Time)
		if !ok {
			return output{}, errors.New("userstail: wipe_due_at is not a timestamp")
		}
		layout := "2006-01-02T15:04:05Z"
		if at.Nanosecond()/1000 != 0 {
			layout = "2006-01-02T15:04:05.000000Z"
		}
		wipe := at.UTC().Format(layout)
		body.WipeAt = &wipe
	}
	return output{Body: body}, nil
}

// whole is _summary_count: max(0, int(float(value or 0))), and 0 when that raises.
func whole(v any) int64 {
	var f float64
	switch x := v.(type) {
	case int64:
		f = float64(x)
	case float64:
		f = x
	case bool:
		if x {
			f = 1
		}
	case string:
		parsed, err := strconv.ParseFloat(strings.TrimSpace(x), 64)
		if err != nil {
			return 0
		}
		f = parsed
	}
	if math.IsNaN(f) || math.IsInf(f, 0) || f < 1 {
		return 0
	}
	return int64(min(f, math.MaxInt64))
}
