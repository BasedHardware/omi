// Package convwrite declares the unmounted conversation mutation surface.
package convwrite

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Request contains only validated inputs. Tenant identity comes exclusively from Call.
type Request struct {
	Action, ID, Text, Old, Kind, Value, SegmentID, Language, Source string
	AppID                                                           *string
	Flag, Train                                                     bool
	IDs                                                             []string
	Indices                                                         []int
	Values                                                          []bool
	Index, Speaker                                                  *int
	Range                                                           *[2]float64
}

// Writer commits local changes and admits any required external work.
type Writer interface {
	Execute(context.Context, apix.Call, Request) (apix.Output, error)
}

const base = "/v1/conversations/{conversation_id}"

// Unit builds routes without opening clients or installing handlers.
func Unit(w Writer) apix.Unit {
	u := apix.Unit{Name: "convwrite", Reasons: []apix.Reason{"conversation_refused", "conversation_unavailable"}}
	for _, r := range []struct {
		method, path, action string
		body                 bool
	}{
		{"PATCH", "/title", "title", false}, {"PATCH", "/starred", "starred", false},
		{"PATCH", "/visibility", "visibility", false}, {"PATCH", "/summary", "summary", true},
		{"DELETE", "/calendar-event", "unlink", false}, {"POST", "/calendar-event", "link", true},
		{"POST", "/calendar-event/auto-link", "auto", false}, {"POST", "/capture-group/separate", "separate", false},
		{"PATCH", "/events", "events", true}, {"PATCH", "/action-items", "tasks", true},
		{"PATCH", "/action-items/{action_item_idx}", "rename", true}, {"DELETE", "/action-items", "remove", true},
		{"PATCH", "/segments/text", "text", true}, {"PATCH", "/segments/{segment_idx}/assign", "segment", false},
		{"PATCH", "/assign-speaker/{speaker_id}", "speaker", true}, {"PATCH", "/segments/assign-bulk", "bulk", true},
		{"DELETE", "", "delete", false}, {"POST", "/reprocess", "reprocess", false},
		{"POST", "/share-email", "email", true}, {"POST", "/merge", "merge", true},
	} {
		path := base + r.path
		if r.action == "merge" {
			path = "/v1/conversations/merge"
		}
		policy := apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
			Deletion: apix.GateEnforced, Timeout: apix.TimeoutDefault, Surface: apix.SurfaceFirstPartyApp,
			DataDomain: apix.DomainConversations, RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone}
		if r.body {
			policy.MaxBodyBytes = 1 << 20
		}
		if r.action == "merge" || r.action == "reprocess" {
			limit := 5
			if r.action == "reprocess" {
				limit = 10
			}
			policy.RateLimit = apix.RateLimit{Name: "conversations:" + r.action, Subject: apix.SubjectUID, Max: limit, Window: time.Hour, Outage: apix.OutageAllow}
		}
		u.Routes = append(u.Routes, apix.Route{Method: r.method, Pattern: path, Policy: policy,
			Handle: apix.Typed(func(in apix.Input) (Request, *apix.Error) { return decode(r.action, r.body, in) }, w.Execute, func(out apix.Output) apix.Output { return out })})
	}
	return u
}

// Refuse preserves FastAPI's detail envelope for domain errors.
func Refuse(status int, detail string) *apix.Error {
	e := &apix.Error{Status: status, Detail: detail, Reason: "conversation_refused"}
	if status >= 500 {
		e.Reason = "conversation_unavailable"
	}
	return e
}
