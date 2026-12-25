// Package users declares the authenticated user settings surface.
package users

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func policy(effect apix.Effect, body int64) apix.Policy {
	return apix.Policy{
		Effect: effect,
		Auth:   []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: body, JSONBody: body != apix.BodyNone,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
	}
}

func (p Ports) routes() []apix.Route {
	const bodyLimit = 64 << 10
	get := policy(apix.EffectPureRead, apix.BodyNone)
	// Python optionally fills typed Redis projections for these two settings.
	cached := policy(apix.EffectReadWithCache, apix.BodyNone)
	bodylessWrite := policy(apix.EffectMutation, apix.BodyNone)
	body := policy(apix.EffectMutation, bodyLimit)
	// Python's get_current_user_uid records platform and device activity on these two, and
	// background and onboarding-only clients have no other activity path (SCA-9189).
	activity := body
	activity.AuthActivity = apix.AuthWithActivityHooks
	firebaseGet, firebaseBody := get, body
	firebaseGet.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	firebaseBody.Auth = firebaseGet.Auth
	feedbackPolicy := body
	feedbackPolicy.RateLimit = apix.RateLimit{
		Name: "memories:modify", Subject: apix.SubjectUID, Max: 120, Window: time.Hour, Outage: apix.OutageAllow,
	}
	return []apix.Route{
		{Method: "GET", Pattern: "/v1/users/assistant-settings", Policy: get, Handle: apix.Typed(nothing, p.getAssistant, output)},
		{Method: "PATCH", Pattern: "/v1/users/assistant-settings", Policy: body, Handle: apix.Typed(decodeAssistant, p.setAssistant, output)},
		{Method: "PATCH", Pattern: "/v1/users/geolocation", Policy: activity, Handle: apix.Typed(decodeGeolocation, p.setGeolocation, output)},
		{Method: "POST", Pattern: "/v1/users/pendant-stop-feedback", Policy: feedbackPolicy, Handle: apix.Typed(decodeFeedback, p.submitFeedback, noContent)},
		{Method: "DELETE", Pattern: "/v1/users/preferences/app", Policy: bodylessWrite, Handle: apix.Typed(nothing, p.clearPreferredApp, output)},
		{Method: "GET", Pattern: "/v1/users/profile", Policy: get, Handle: apix.Typed(nothing, p.profile, output)},
		{Method: "GET", Pattern: "/v1/users/available-languages", Policy: firebaseGet, Handle: apix.Typed(nothing, catalog, output)},
		{Method: "GET", Pattern: "/v1/users/language", Policy: cached, Handle: read(p, language)},
		{Method: "PATCH", Pattern: "/v1/users/language", Policy: body, Handle: apix.Typed(decodeLanguage, p.setLanguage, output)},
		{Method: "GET", Pattern: "/v1/users/transcription-preferences", Policy: cached, Handle: read(p, preferences)},
		{Method: "PATCH", Pattern: "/v1/users/transcription-preferences", Policy: body, Handle: apix.Typed(decodePreferences, p.write, output)},
		{Method: "GET", Pattern: "/v1/users/store-recording-permission", Policy: get, Handle: read(p, recording)},
		{Method: "POST", Pattern: "/v1/users/store-recording-permission", Policy: bodylessWrite, Handle: apix.Typed(decodeRecording, p.write, output)},
		{Method: "GET", Pattern: "/v1/users/private-cloud-sync", Policy: get, Handle: read(p, privateSync)},
		{Method: "PATCH", Pattern: "/v1/users/onboarding", Policy: activity, Handle: apix.Typed(decodeOnboarding, p.write, output)},
		{Method: "GET", Pattern: "/v1/users/training-data-opt-in", Policy: get, Handle: read(p, training)},
		{Method: "GET", Pattern: "/v1/users/location-context-consent", Policy: firebaseGet, Handle: read(p, p.getConsent)},
		{Method: "PUT", Pattern: "/v1/users/location-context-consent", Policy: firebaseBody, Handle: apix.Typed(decodeConsent, p.setConsent, output)},
	}
}

type projection func(Settings, string) (answer, error)

func read(p Ports, project projection) apix.HandlerFunc {
	return apix.Typed(nothing, func(ctx context.Context, call apix.Call, _ struct{}) (answer, error) {
		state, err := p.Store.Read(ctx, call)
		if err != nil {
			return nil, err
		}
		return project(state, call.Tenant())
	}, output)
}
