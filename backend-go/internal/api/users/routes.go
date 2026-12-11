// Package users declares the authenticated user settings surface.
package users

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func policy(body int64) apix.Policy {
	return apix.Policy{
		Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: body,
		Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile,
	}
}

func (p Ports) routes() []apix.Route {
	const bodyLimit = 64 << 10
	get := policy(apix.BodyNone)
	body := policy(bodyLimit)
	firebaseGet, firebaseBody := get, body
	firebaseGet.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	firebaseBody.Auth = firebaseGet.Auth
	return []apix.Route{
		{Method: "GET", Pattern: "/v1/users/profile", Policy: get, Handle: apix.Typed(nothing, p.profile, output)},
		{Method: "GET", Pattern: "/v1/users/available-languages", Policy: firebaseGet, Handle: apix.Typed(nothing, catalog, output)},
		{Method: "GET", Pattern: "/v1/users/language", Policy: get, Handle: read(p, language)},
		{Method: "PATCH", Pattern: "/v1/users/language", Policy: body, Handle: apix.Typed(decodeLanguage, p.setLanguage, output)},
		{Method: "GET", Pattern: "/v1/users/transcription-preferences", Policy: get, Handle: read(p, preferences)},
		{Method: "PATCH", Pattern: "/v1/users/transcription-preferences", Policy: body, Handle: apix.Typed(decodePreferences, p.write, output)},
		{Method: "GET", Pattern: "/v1/users/store-recording-permission", Policy: get, Handle: read(p, recording)},
		{Method: "POST", Pattern: "/v1/users/store-recording-permission", Policy: get, Handle: apix.Typed(decodeRecording, p.write, output)},
		{Method: "GET", Pattern: "/v1/users/private-cloud-sync", Policy: get, Handle: read(p, privateSync)},
		{Method: "PATCH", Pattern: "/v1/users/onboarding", Policy: body, Handle: apix.Typed(decodeOnboarding, p.write, output)},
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
