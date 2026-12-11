// Package updates is the firmware and desktop update API unit: what a device or a desktop
// app is told to install. Every decision is a rule in rules/; a handler loads facts through
// a port, calls one rule and encodes the answer.
//
// Design, Python citations, departures: docs/ports/updates/DESIGN.md.
package updates

import (
	"crypto/subtle"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Name is the unit's name: its directory under internal/api.
const Name = "updates"

type unit struct{ ports Ports }

// Unit returns the unit's routes. Building it does no I/O. It fails when a port is missing.
func Unit(p Ports) (apix.Unit, error) {
	if err := p.validate(); err != nil {
		return apix.Unit{}, err
	}
	return apix.Unit{Name: Name, Reasons: Reasons(), Routes: unit{ports: p}.routes()}, nil
}

// public is the policy of a route anyone may call.
func public(domain apix.DataDomain, surface apix.Surface) apix.Policy {
	return apix.Policy{
		Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: surface, DataDomain: domain,
	}
}

func (u unit) routes() []apix.Route {
	desktop := public(apix.DomainDesktopUpdates, apix.SurfaceDesktopUpdate)
	firmware := public(apix.DomainFirmware, apix.SurfaceFirstPartyApp)
	latest := firmware
	latest.OptionalFirebaseAudience = true
	latest.Headers = []string{appChannelHeader}
	admin := desktop
	admin.Auth, admin.Surface = []apix.AuthClass{apix.AuthAdminKey}, apix.SurfaceAdmin
	get := func(pattern string, policy apix.Policy, handle apix.HandlerFunc) apix.Route {
		return apix.Route{Method: "GET", Pattern: pattern, Policy: policy, Handle: handle}
	}
	return append([]apix.Route{
		get("/v2/firmware/latest", latest, apix.Typed(decodeFirmware(firmwareLatest), u.firmware, encodeFirmware)),
		get("/v2/firmware/stable", firmware, apix.Typed(decodeFirmware(firmwareStable), u.firmware, encodeFirmware)),
		get("/v2/firmware/version", firmware, apix.Typed(decodeFirmware(firmwareVersion), u.firmware, encodeFirmware)),
		get("/v2/desktop/appcast.xml", desktop, apix.Typed(decodeAppcast, u.appcast, encodePage)),
		get("/v2/desktop/download/latest", desktop, apix.Typed(decodeDownloadLatest, u.download, encodePage)),
		get("/v2/desktop/download/beta", desktop, apix.Typed(decodeDownloadBeta, u.download, encodePage)),
		get("/v2/desktop/update-feed/windows", desktop, apix.Typed(decodeWindows, u.windowsFeed, encodeFeed)),
		get("/v2/desktop/download/windows", desktop, apix.Typed(decodeWindows, u.downloadWindows, encodePage)),
		get("/v2/desktop/previews/{slug}", desktop, apix.Typed(decodePreview(false), u.preview, encodePage)),
		get("/v2/desktop/previews/{slug}/{source_sha}", desktop, apix.Typed(decodePreview(true), u.preview, encodePage)),
		get("/v2/desktop/update-policy", desktop, apix.Typed(decodePolicy, u.policy, encodePolicy)),
		{
			Method: "POST", Pattern: "/v2/desktop/clear-cache", Policy: admin,
			Handle: apix.Typed(decodeNothing, u.clearCache, encodeCleared),
		},
	}, u.registryRoutes(desktop)...)
}

func (u unit) registryRoutes(policy apix.Policy) []apix.Route {
	admin := policy
	admin.Auth = []apix.AuthClass{apix.AuthAdminKey}
	write := admin
	write.MaxBodyBytes = 64 << 10
	signed := write
	signed.Auth = []apix.AuthClass{apix.AuthSignedToken}
	previewPublish := verifyCapability("Secret-Key", "", u.ports.PreviewKey, 403, "You are not authorized to publish desktop previews")
	previewDelist := verifyCapability("Secret-Key", "", u.ports.PreviewKey, 403, "You are not authorized to delist desktop previews")
	beta := verifyCapability("Authorization", "Bearer ", u.ports.BetaPromotionKey, 401, "Unauthorized")
	return []apix.Route{
		{Method: "POST", Pattern: "/v2/desktop/releases", Policy: write, Handle: apix.Typed(decodeRegistryObject, u.register, encodeCreated)},
		{Method: "GET", Pattern: "/v2/desktop/releases/{release_id}", Policy: admin, Handle: apix.Typed(decodeReleaseID, u.release, encodeObject)},
		{Method: "POST", Pattern: "/v2/desktop/channels/promote", Policy: write, Handle: apix.Typed(decodeMove, u.promote, encodeObject)},
		{Method: "POST", Pattern: "/v2/desktop/previews/publish", Policy: signed, Verify: previewPublish, Handle: apix.Typed(decodePublish, u.publish, encodeCreated)},
		{Method: "DELETE", Pattern: "/v2/desktop/previews/{slug}", Policy: signed, Verify: previewDelist, Handle: apix.Typed(decodeDelist, u.delist, encodeObject)},
		{Method: "POST", Pattern: "/v2/desktop/beta/candidates/reserve", Policy: signed, Verify: beta, Handle: apix.Typed(decodeCandidate, u.reserve, encodeObject)},
		{Method: "POST", Pattern: "/v2/desktop/beta/promote-candidate", Policy: signed, Verify: beta, Handle: apix.Typed(decodeCandidate, u.admit, encodeObject)},
		{Method: "PUT", Pattern: "/v2/desktop/beta/admission", Policy: write, Handle: apix.Typed(decodeAdmission, u.setAdmission, encodeObject)},
		{Method: "POST", Pattern: "/v2/desktop/beta/breakglass", Policy: write, Handle: apix.Typed(decodeIncident, u.breakglass, encodeObject)},
	}
}

func verifyCapability(header, prefix, secret string, status int, detail string) apix.SignedVerifier {
	return func(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
		value, ok := strings.CutPrefix(in.Header(header), prefix)
		if secret != "" && ok && subtle.ConstantTimeCompare([]byte(value), []byte(secret)) == 1 {
			return apix.Principal{Class: apix.AuthSignedToken}, nil
		}
		reason := apix.ReasonUnauthenticated
		if status == 403 {
			reason = apix.ReasonForbidden
		}
		return apix.Principal{}, &apix.Error{Status: status, Reason: reason, Detail: detail}
	}
}
