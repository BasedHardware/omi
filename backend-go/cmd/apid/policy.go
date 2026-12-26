package main

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// Constrain the shared family policies at the serving boundary. The shell uses
// these declarations, never a constructor's broader authentication defaults.
func applyManifestPolicy(r *apix.Route) {
	key := r.Method + " " + r.Pattern
	switch key {
	case "DELETE /v1/conversations/{conversation_id}/screenshots",
		"DELETE /v1/conversations/{conversation_id}/screenshots/{frame_id}",
		"DELETE /v1/goals/{goal_id}/focus",
		"GET /v1/candidates",
		"GET /v1/candidates/control",
		"GET /v1/candidates/{candidate_id}",
		"GET /v1/conversations/{conversation_id}/action-items/count",
		"GET /v1/conversations/{conversation_id}/photos",
		"GET /v1/conversations/{conversation_id}/photos/{photo_id}/image",
		"GET /v1/conversations/{conversation_id}/screenshots",
		"GET /v1/frame-requests/pending",
		"GET /v1/frame-requests/status/{request_id}",
		"GET /v1/goals/canonical/list",
		"GET /v1/goals/{goal_id}",
		"GET /v1/goals/{goal_id}/detail",
		"GET /v1/goals/{goal_id}/progress-events",
		"GET /v1/knowledge-graph/canonical",
		"GET /v1/screen-frame-egress/settings",
		"GET /v1/workstreams/{workstream_id}/artifacts",
		"GET /v1/workstreams/{workstream_id}/checkpoints",
		"GET /v1/workstreams/{workstream_id}/events",
		"GET /v2/desktop/messages/reconcile",
		"PATCH /v1/conversations/{conversation_id}/screenshot-sharing",
		"PATCH /v1/screen-frame-egress/settings",
		"PATCH /v1/workstreams/{workstream_id}",
		"PATCH /v1/workstreams/{workstream_id}/artifacts/{artifact_id}/status",
		"POST /v1/action-items/restore-legacy-conversation-items",
		"POST /v1/candidates/migrate-staged",
		"POST /v1/candidates/{candidate_id}/expire",
		"POST /v1/candidates/{candidate_id}/reject",
		"POST /v1/frame-requests",
		"POST /v1/frame-requests/{request_id}/promote",
		"POST /v1/frame-requests/{request_id}/state",
		"POST /v1/frame-requests/{request_id}/upload",
		"POST /v1/goals/canonical",
		"POST /v1/goals/{goal_id}/focus",
		"POST /v1/goals/{goal_id}/lifecycle",
		"POST /v1/goals/{goal_id}/progress-events",
		"POST /v1/mobile/feedback",
		"POST /v1/screen-activity/sync",
		"POST /v1/users/desktop-usage/daily",
		"POST /v1/workstreams/{workstream_id}/artifacts",
		"POST /v1/workstreams/{workstream_id}/events",
		"POST /v2/sync-capture-end",
		"POST /v2/sync-capture-manifest",
		"PUT /v1/workstreams/{workstream_id}/checkpoints/{runtime_id}":
		r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	}
	switch key {
	case "GET /v1/messaging/links":
		r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
		r.Policy.DataDomain = apix.DomainChat
	case "GET /v2/desktop/messages/reconcile", "GET /v1/users/daily-summaries/search",
		"POST /v1/attention-items/{item_id}/dismiss", "GET /v1/attention-items", "POST /v1/attention-items/seen":
		r.Policy.DataDomain = apix.DomainConversations
	case "GET /v1/conversations/{conversation_id}/photos":
		r.Policy.DataDomain = apix.DomainUserProfile
	case "POST /v1/users/developer/button-event":
		r.Policy.Surface = apix.SurfaceFirstPartyApp
	case "GET /v1/knowledge-graph/canonical":
		r.Policy.RateLimit.Outage = apix.OutageRefuse
	case "POST /v1/screen-activity/sync":
		r.Policy.RateLimit.Name = "frame_requests:read"
		r.Policy.RateLimit.Max = 120
	}
}
