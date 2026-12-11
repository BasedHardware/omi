// Package updates is the firmware and desktop update API unit: what a device or a desktop
// app is told to install. Every decision is a rule in rules/; a handler loads facts through
// a port, calls one rule and encodes the answer.
//
// Design, Python citations, departures: docs/ports/updates/DESIGN.md.
package updates

import (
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
	// The newest-firmware check reads the caller's account only to place it in a release's
	// audience. A request with no token, or one that does not verify, is an anonymous
	// request, never a refused one: Firebase is tried first and "none" accepts the rest.
	latest := firmware
	latest.Auth = []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthNone}
	latest.Headers = []string{appChannelHeader}
	admin := desktop
	admin.Auth, admin.Surface = []apix.AuthClass{apix.AuthAdminKey}, apix.SurfaceAdmin
	get := func(pattern string, policy apix.Policy, handle apix.HandlerFunc) apix.Route {
		return apix.Route{Method: "GET", Pattern: pattern, Policy: policy, Handle: handle}
	}
	return []apix.Route{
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
	}
}
