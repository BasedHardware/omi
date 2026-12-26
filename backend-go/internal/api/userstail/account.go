package userstail

import (
	"context"
	"encoding/json"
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
type Deletion struct{ Marker, Held, Backlog object }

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
	HeldRecordings       json.Number `json:"held_recordings"`
	HeldAudioSeconds     json.Number `json:"held_audio_seconds"`
	BacklogConversations json.Number `json:"backlog_conversations"`
	BacklogSeconds       json.Number `json:"backlog_seconds"`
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
	}
	if due := d.Marker["wipe_due_at"]; body.Pending && due != nil {
		at, aware, ok := deletionTime(due)
		if !ok {
			return output{}, errors.New("userstail: wipe_due_at is not a timestamp")
		}
		layout := "2006-01-02T15:04:05"
		if at.Nanosecond()/1000 != 0 {
			layout += ".000000"
		}
		if aware {
			layout += "Z07:00"
		}
		wipe := at.Format(layout)
		body.WipeAt = &wipe
	}
	return output{Body: body}, nil
}

// Pydantic accepts epoch seconds, milliseconds and zone-less ISO values
// in addition to Firestore timestamps. Only aware values carry a suffix.
func deletionTime(value any) (time.Time, bool, bool) {
	var epoch float64
	switch x := value.(type) {
	case time.Time:
		return x.UTC(), true, true
	case int64:
		epoch = float64(x)
	case float64:
		epoch = x
	case string:
		if len(x) > 10 && strings.ContainsRune("Tt _", rune(x[10])) {
			x = x[:10] + "T" + x[11:]
		}
		for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04Z07:00", "2006-01-02T15:04:05", "2006-01-02T15:04", time.DateOnly} {
			if at, e := time.Parse(layout, x); e == nil && at.Year() > 0 {
				return at, strings.HasSuffix(layout, "Z07:00"), true
			}
		}
		n, e := strconv.ParseFloat(x, 64)
		if e != nil || strings.Trim(x, "0123456789+-.") != "" {
			return time.Time{}, false, false
		}
		epoch = n
	default:
		return time.Time{}, false, false
	}
	if math.Abs(epoch) > 20_000_000_000 {
		epoch /= 1000
	}
	if math.IsNaN(epoch) || epoch < -62135596800 || epoch >= 253402300800 {
		return time.Time{}, false, false
	}
	seconds, sub := math.Modf(epoch)
	return time.Unix(int64(seconds), int64(math.Round(sub*1e6))*1000).UTC(), true, true
}

// whole is _summary_count: max(0, int(float(value or 0))), and 0 when that raises.
func whole(v any) json.Number {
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
			return "0"
		}
		f = parsed
	}
	if math.IsNaN(f) || math.IsInf(f, 0) || f < 1 {
		return "0"
	}
	return json.Number(strconv.FormatFloat(math.Trunc(f), 'f', 0, 64))
}
