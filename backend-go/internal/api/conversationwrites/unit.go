// Package conversationwrites serves staged conversation edits.
package conversationwrites

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversationwrites/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Kind identifies the field or field group edited.
type Kind string

// Slice 1 edit kinds.
const (
	Title      Kind = "title"
	Starred    Kind = "starred"
	Visibility Kind = "visibility"
	Summary    Kind = "summary"
	Events     Kind = "events"
)

// Edit carries one decoded request.
type Edit struct {
	ID      string
	Kind    Kind
	Text    string
	AppID   *string
	Starred bool
	Indices []int
	Values  []bool
}

// Committed carries the edited row and its server version from the same commit.
type Committed struct {
	Fields  map[string]any
	Version time.Time
}

// Store applies one edit and returns its committed projection input.
type Store interface {
	Apply(context.Context, apix.Call, Edit) (Committed, error)
}

// HealResult controls whether the handler opens a fresh edit transaction.
type HealResult uint8

// Outcomes from the recovery owner.
const (
	RecoveryUnavailable HealResult = iota
	NotEligible
	Healed
)

// Heal owns eligibility, the external write fence and credits invalidation.
type Heal interface {
	Heal(context.Context, apix.Call, string) HealResult
}

// ViewFunc renders the edited snapshot for title and starred responses.
type ViewFunc func(context.Context, apix.Call, Committed, Kind) (map[string]any, error)

// Hints refreshes derived caches after commit.
type Hints interface {
	Visibility(context.Context, apix.Call, string, string)
	PeopleStats(context.Context, apix.Call)
}

// Ports supplies the store and the dependencies needed to mount routes.
type Ports struct {
	Store        Store
	Heal         Heal
	View         ViewFunc
	Hints        Hints
	IndexedEdits bool
}

const (
	reasonMissing    apix.Reason = "conversation_write_missing"
	reasonLocked     apix.Reason = "conversation_write_locked"
	reasonRecovery   apix.Reason = "conversation_write_recovery_unavailable"
	reasonAppMissing apix.Reason = "conversation_write_app_missing"
	reasonAmbiguous  apix.Reason = "conversation_write_app_ambiguous"
)

// Reasons lists the response labels emitted by this unit.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonMissing, reasonLocked, reasonRecovery, reasonAppMissing, reasonAmbiguous}
}

// Unit registers the routes whose staging dependencies are available.
func Unit(p Ports) apix.Unit {
	u := apix.Unit{Name: "conversations-write", Reasons: Reasons()}
	if p.Store == nil || p.Heal == nil {
		return u
	}
	if p.Hints != nil {
		u.Routes = append(u.Routes, p.route(Visibility, apix.BodyNone))
	}
	if p.View != nil {
		u.Routes = append(u.Routes, p.route(Starred, apix.BodyNone))
	}
	if p.IndexedEdits && p.Hints != nil {
		u.Routes = append(u.Routes, p.route(Summary, 1<<20), p.route(Events, 1<<20))
		if p.View != nil {
			u.Routes = append(u.Routes, p.route(Title, apix.BodyNone))
		}
	}
	return u
}

func (p Ports) route(kind Kind, limit int64) apix.Route {
	return apix.Route{Method: "PATCH", Pattern: "/v1/conversations/{conversation_id}/" + string(kind),
		Policy: apix.Policy{Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
			Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault,
			MaxBodyBytes: limit, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations},
		Handle: apix.Typed(func(in apix.Input) (Edit, *apix.Error) { return decode(in, kind) }, p.apply,
			func(body map[string]any) apix.Output { return apix.Output{Body: body} }),
	}
}

func (p Ports) apply(ctx context.Context, call apix.Call, edit Edit) (map[string]any, error) {
	row, err := p.Store.Apply(ctx, call, edit)
	if errors.Is(err, rules.ErrLocked) {
		switch p.Heal.Heal(ctx, call, edit.ID) {
		case Healed:
			row, err = p.Store.Apply(ctx, call, edit)
		case NotEligible:
		case RecoveryUnavailable:
			fallthrough
		default:
			return nil, refusal(503, reasonRecovery, "Saved conversation access could not be restored. Please retry.")
		}
	}
	if err != nil {
		return nil, refused(err)
	}
	body := map[string]any{"status": "Ok"}
	switch edit.Kind {
	case Visibility:
		p.Hints.Visibility(ctx, call, edit.ID, edit.Text)
	case Events:
		p.Hints.PeopleStats(ctx, call)
	case Title, Starred:
		view, err := p.View(ctx, call, row, edit.Kind)
		if err != nil {
			return nil, err
		}
		// The mutation response carries stored timing. The detail renderer
		// also derives timing for legacy rows served by the read endpoint.
		for _, key := range []string{"arrival_at", "clock", "recorded_start", "recorded_end"} {
			view[key] = row.Fields[key]
		}
		body["conversation"] = view
	case Summary:
	}
	return body, nil
}

func refusal(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

func refused(err error) error {
	switch {
	case errors.Is(err, rules.ErrMissing):
		return refusal(404, reasonMissing, "Conversation not found")
	case errors.Is(err, rules.ErrLocked), errors.Is(err, rules.ErrDeferred):
		return refusal(402, reasonLocked, "A paid plan is required to access this conversation.")
	case errors.Is(err, rules.ErrAppMissing):
		return refusal(404, reasonAppMissing, "App summary not found for this conversation")
	case errors.Is(err, rules.ErrAppAmbiguous):
		return refusal(409, reasonAmbiguous, "Multiple summaries share this app ID; edit cannot be targeted safely")
	default:
		return err
	}
}
