package usercontent

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ErrAccountGateBusy means a destructive operation owns the account or a delete
// exhausted transaction retries.
var ErrAccountGateBusy = errors.New("user content account gate busy")

// ErrUnsafeWebhookURL means the configured destination failed public URL validation.
var ErrUnsafeWebhookURL = errors.New("user content unsafe webhook URL")

// WebhookType is the closed set of developer webhook types accepted by Python.
type WebhookType string

// Developer webhook types from models/users.py.
const (
	AudioBytes          WebhookType = "audio_bytes"
	AudioBytesWebsocket WebhookType = "audio_bytes_websocket"
	RealtimeTranscript  WebhookType = "realtime_transcript"
	MemoryCreated       WebhookType = "memory_created"
	DaySummary          WebhookType = "day_summary"
	ButtonEventWebhook  WebhookType = "button_event"
)

// ButtonEvent is the validated gesture forwarded to developer delivery. Timestamp
// is serialized in Python's datetime.isoformat form, and SessionID may be nil.
type ButtonEvent struct {
	Gesture   string
	DeviceID  string
	EventID   string
	Timestamp string
	SessionID *string
}

// ContentDeleter owns the two fenced Slice B1a deletes.
type ContentDeleter interface {
	DeleteRecap(context.Context, apix.Call, string) error
	DeleteProfile(context.Context, apix.Call) error
}

// DeveloperWebhooks owns the Slice B2 configuration and delivery entry points.
type DeveloperWebhooks interface {
	ConfigureWebhook(context.Context, apix.Call, WebhookType, string) error
	WebhookURL(context.Context, apix.Call, WebhookType) (string, error)
	ToggleWebhook(context.Context, apix.Call, WebhookType, bool) error
	WebhookStatus(context.Context, apix.Call) (map[WebhookType]bool, error)
	ButtonEvent(context.Context, apix.Call, ButtonEvent) error
}

// SliceBUnit declares the eight staging routes. Mount it independently of the
// Slice A unit until the Captain registers the new routes and closes the gates.
func SliceBUnit(deletes ContentDeleter, webhooks DeveloperWebhooks) apix.Unit {
	owner := apix.Policy{Effect: apix.EffectMutation,
		Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
	}
	recapDelete := owner
	recapDelete.AuthActivity = apix.AuthWithActivityHooks
	recapDelete.BYOK = apix.BYOKValidate
	developer := owner
	developer.Surface = apix.SurfaceDeveloperAPI
	read := developer
	read.Effect, read.AuthActivity = apix.EffectPureRead, apix.AuthWithActivityHooks
	body := developer
	body.MaxBodyBytes = 512 << 10
	body.JSONBody = true

	const root = "/v1/users"
	const webhook = root + "/developer/webhook/{wtype}"
	return apix.Unit{
		Name:    "user-content",
		Reasons: []apix.Reason{"content_missing", "content_unavailable", "account_gate_busy", "invalid_webhook_url"},
		Routes: []apix.Route{
			{Method: "DELETE", Pattern: root + "/daily-summaries/{summary_id}", Policy: recapDelete, Handle: sliceBRoute(path("summary_id"), "Daily summary not found",
				func(ctx context.Context, c apix.Call, id string) (apix.Output, error) {
					return sliceBOK(), deletes.DeleteRecap(ctx, c, id)
				})},
			{Method: "DELETE", Pattern: root + "/ai-profile", Policy: owner, Handle: sliceBRoute(empty, "User not found",
				func(ctx context.Context, c apix.Call, _ struct{}) (apix.Output, error) {
					return apix.Output{Status: 204}, deletes.DeleteProfile(ctx, c)
				})},
			{Method: "POST", Pattern: webhook, Policy: body, Handle: sliceBRoute(decodeWebhookSetting, "",
				func(ctx context.Context, c apix.Call, req webhookSetting) (apix.Output, error) {
					return sliceBOK(), webhooks.ConfigureWebhook(ctx, c, req.kind, req.url)
				})},
			{Method: "GET", Pattern: webhook, Policy: read, Handle: sliceBRoute(decodeWebhookType, "",
				func(ctx context.Context, c apix.Call, kind WebhookType) (apix.Output, error) {
					url, err := webhooks.WebhookURL(ctx, c, kind)
					return apix.Output{Body: Record{"url": url}}, err
				})},
			{Method: "POST", Pattern: webhook + "/disable", Policy: developer, Handle: toggleRoute(webhooks, false)},
			{Method: "POST", Pattern: webhook + "/enable", Policy: developer, Handle: toggleRoute(webhooks, true)},
			{Method: "POST", Pattern: root + "/developer/button-event", Policy: body, Handle: sliceBRoute(decodeButtonEvent, "",
				func(ctx context.Context, c apix.Call, event ButtonEvent) (apix.Output, error) {
					return sliceBOK(), webhooks.ButtonEvent(ctx, c, event)
				})},
			{Method: "GET", Pattern: root + "/developer/webhooks/status", Policy: developer, Handle: sliceBRoute(empty, "",
				func(ctx context.Context, c apix.Call, _ struct{}) (apix.Output, error) {
					states, err := webhooks.WebhookStatus(ctx, c)
					return apix.Output{Body: states}, err
				})},
		},
	}
}

func toggleRoute(webhooks DeveloperWebhooks, enabled bool) apix.HandlerFunc {
	return sliceBRoute(decodeWebhookType, "", func(ctx context.Context, c apix.Call, kind WebhookType) (apix.Output, error) {
		return sliceBOK(), webhooks.ToggleWebhook(ctx, c, kind, enabled)
	})
}

func sliceBOK() apix.Output { return apix.Output{Body: statusResponse("ok")} }

func sliceBRoute[T any](decode func(apix.Input) (T, *apix.Error), missing string, run func(context.Context, apix.Call, T) (apix.Output, error)) apix.HandlerFunc {
	return apix.Typed(decode, func(ctx context.Context, c apix.Call, req T) (apix.Output, error) {
		out, err := run(ctx, c, req)
		switch {
		case errors.Is(err, ErrMissing):
			return apix.Output{}, &apix.Error{Status: 404, Reason: "content_missing", Detail: missing}
		case errors.Is(err, ErrUnavailable):
			return apix.Output{}, &apix.Error{Status: 503, Reason: "content_unavailable", Detail: "User content unavailable"}
		case errors.Is(err, ErrAccountGateBusy):
			return apix.Output{}, &apix.Error{Status: 409, Reason: "account_gate_busy", Detail: "account_gate_busy", Header: map[string]string{"Retry-After": "2"}}
		case errors.Is(err, ErrUnsafeWebhookURL):
			return apix.Output{}, &apix.Error{Status: 400, Reason: "invalid_webhook_url", Detail: "Webhook URL must be a valid public http(s) address"}
		default:
			return out, err
		}
	}, func(out apix.Output) apix.Output { return out })
}
