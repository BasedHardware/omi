package screenframes

import (
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const (
	reasonHistory     apix.Reason = "screen_frames_history"
	reasonUnavailable apix.Reason = "screen_frames_unavailable"
	reasonMissing     apix.Reason = "screen_frames_missing"
	reasonOwner       apix.Reason = "frame_request_owner_mismatch"
	reasonConflict    apix.Reason = "frame_request_conflict"
	reasonImage       apix.Reason = "frame_image_invalid"
)

type service struct {
	Ports
	signer Signer
}

// Unit declares the direct screen-frames routes. Adjudication stays on Python.
func Unit(ports Ports) apix.Unit {
	return WithOwnerStorage(ports, ports.Bucket, ports.Objects)
}

// WithOwnerStorage supplies the approved-image bucket to authenticated
// screenshot operations. Other object operations keep their own storage ports.
func WithOwnerStorage(ports Ports, bucket string, objects Signer) apix.Unit {
	s := service{ports, ports.Objects}
	owner := s
	owner.Bucket = bucket
	owner.signer = objects
	routes := []apix.Route{
		route(apix.EffectMutation, "POST", "/v1/screen-activity/sync", 8<<20, "screen_activity:sync", 600, apix.DomainUserProfile, apix.Typed(decodeSync, s.sync, body)),
		route(apix.EffectPureRead, "GET", "/v1/screen-activity", apix.BodyNone, "", 0, apix.DomainUserProfile, apix.Typed(decodeActivity, s.activity, body)),
		route(apix.EffectPureRead, "GET", "/v1/screen-activity/summary", apix.BodyNone, "", 0, apix.DomainUserProfile, apix.Typed(decodeSummary, s.summary, body)),
		route(apix.EffectMutation, "POST", "/v1/frame-requests", 4096, "frame_requests:write", 120, apix.DomainUserProfile, apix.Typed(decodeCreate, s.create, body)),
		route(apix.EffectPureRead, "GET", "/v1/frame-requests/status/{request_id}", apix.BodyNone, "frame_requests:read", 120, apix.DomainUserProfile, apix.Typed(decodeStatus, s.status, body)),
		route(apix.EffectMutation, "GET", "/v1/frame-requests/pending", apix.BodyNone, "frame_requests:read", 120, apix.DomainUserProfile, apix.Typed(decodePending, s.pending, body)),
		route(apix.EffectMutation, "POST", "/v1/frame-requests/{request_id}/state", 4096, "frame_requests:write", 120, apix.DomainUserProfile, apix.Typed(decodeState, s.transition, body)),
		route(apix.EffectMutation, "POST", "/v1/frame-requests/{request_id}/upload", MaxUploadBytes+(64<<10), "frame_requests:upload", 30, apix.DomainUserProfile, apix.Typed(decodeUpload, s.upload, body)),
		route(apix.EffectMutation, "POST", "/v1/frame-requests/{request_id}/promote", 4096, "frame_requests:write", 120, apix.DomainUserProfile, apix.Typed(decodePromotion, s.promote, body)),
		route(apix.EffectPureRead, "GET", "/v1/conversations/{conversation_id}/photos/{photo_id}/image", apix.BodyNone, "frame_requests:read", 120, apix.DomainUserProfile, apix.Typed(decodePhoto, s.photo, raw)),
		route(apix.EffectPureRead, "GET", "/v1/screen-frame-egress/settings", apix.BodyNone, "", 0, apix.DomainUserProfile, apix.Typed(noInput, s.settings, body)),
		route(apix.EffectMutation, "PATCH", "/v1/screen-frame-egress/settings", 1024, "", 0, apix.DomainUserProfile, apix.Typed(decodeSettings, s.setSettings, body)),
		route(apix.EffectMutation, "GET", "/v1/conversations/{conversation_id}/screenshots", apix.BodyNone, "", 0, apix.DomainConversations, apix.Typed(decodeRead, owner.screenshots, body)),
		route(apix.EffectMutation, "DELETE", "/v1/conversations/{conversation_id}/screenshots/{frame_id}", apix.BodyNone, "", 0, apix.DomainConversations, apix.Typed(decodeDelete, owner.deleteFrames, body)),
		route(apix.EffectMutation, "DELETE", "/v1/conversations/{conversation_id}/screenshots", apix.BodyNone, "", 0, apix.DomainConversations, apix.Typed(decodeDelete, owner.deleteFrames, body)),
		route(apix.EffectMutation, "PATCH", "/v1/conversations/{conversation_id}/screenshot-sharing", 1024, "", 0, apix.DomainConversations, apix.Typed(decodeSharing, owner.share, body)),
	}
	for _, i := range []int{12, 15} {
		routes[i].Policy.Headers = []string{"X-App-Platform", "X-App-Version"}
	}
	routes[7].Policy.JSONBody = false // Multipart upload.
	routes[7].Policy.Headers = []string{"Content-Type"}
	// Python refreshes the derived owner hint after Firestore discovery.
	shared := route(apix.EffectReadWithCache, "GET", "/v1/conversations/{conversation_id}/shared/screenshots", apix.BodyNone, "", 0, apix.DomainConversations,
		apix.Typed(conversationID, s.shared, body))
	shared.Policy.Auth = []apix.AuthClass{apix.AuthNone}
	shared.Policy.Deletion, shared.Policy.Surface = apix.GateNone, apix.SurfaceSharedPublic
	return apix.Unit{Name: "screen-frames", Routes: append(routes, shared),
		Reasons: Reasons()}
}

// Reasons lists the closed reasons this unit can emit.
func Reasons() []apix.Reason {
	return []apix.Reason{reasonHistory, reasonUnavailable, reasonMissing, reasonOwner, reasonConflict, reasonImage}
}

func route(effect apix.Effect, method, path string, size int64, rate string, maxRequests int, domain apix.DataDomain, handle apix.HandlerFunc) apix.Route {
	policy := apix.Policy{Effect: effect,
		Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: size, JSONBody: size != apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: domain,
	}
	if rate != "" {
		policy.RateLimit = apix.RateLimit{Name: rate, Subject: apix.SubjectUID, Max: maxRequests, Window: time.Hour, Outage: apix.OutageAllow}
	}
	if effect == apix.EffectPureRead || effect == apix.EffectMutation && (path == "/v1/screen-frame-egress/settings" || strings.Contains(path, "/screenshot")) {
		policy.AuthActivity = apix.AuthWithActivityHooks
	}
	return apix.Route{Method: method, Pattern: path, Policy: policy, Handle: handle}
}

func body[T any](v T) apix.Output                { return apix.Output{Body: v} }
func raw(out apix.Output) apix.Output            { return out }
func noInput(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func refusal(status int, reason apix.Reason, detail string) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}
