// Package updates is the firmware and desktop update API unit: what a device or a desktop
// app is told to install. Every decision is a rule in rules/; a handler loads facts through
// a port, calls one rule and encodes the answer.
//
// Design, Python citations, departures: docs/ports/updates/DESIGN.md.
package updates

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Name is the unit's name: its directory under internal/api.
const Name = "updates"

type unit struct{ ports Ports }

// ReadOnly omits the release feeds and pointers that can populate caches.
func ReadOnly(registry Registry, previews Previews, policies Policies, notices Notices, c clock.Clock) (apix.Unit, error) {
	if registry == nil || previews == nil || policies == nil || notices == nil || c == nil {
		return apix.Unit{}, errors.New("updates: missing read port or clock")
	}
	u := unit{ports: Ports{Registry: registry, Previews: previews, Policies: policies, Notices: notices, Clock: c}}
	return apix.Unit{Name: Name, Routes: u.routes(), Reasons: Reasons()}.PureReads(), nil
}

// Unit returns the unit's routes. Building it does no I/O. It fails when a port is missing.
func Unit(p Ports) (apix.Unit, error) {
	if err := p.validate(); err != nil {
		return apix.Unit{}, err
	}
	return apix.Unit{Name: Name, Reasons: Reasons(), Routes: unit{ports: p}.routes()}, nil
}

// public is the policy of a route anyone may call.
func public(domain apix.DataDomain, surface apix.Surface, effect apix.Effect) apix.Policy {
	return apix.Policy{
		Effect: effect,
		Auth:   []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: surface, DataDomain: domain,
	}
}

func (u unit) routes() []apix.Route {
	desktop := public(apix.DomainDesktopUpdates, apix.SurfaceDesktopUpdate, apix.EffectPureRead)
	live := desktop
	live.Effect = apix.EffectReadWithCache
	firmware := public(apix.DomainFirmware, apix.SurfaceFirstPartyApp, apix.EffectReadWithCache)
	latest := firmware
	latest.OptionalFirebaseAudience = true
	latest.Headers = []string{appChannelHeader}
	admin := desktop
	admin.Auth = []apix.AuthClass{apix.AuthAdminKey}
	get := func(pattern string, policy apix.Policy, handle apix.HandlerFunc) apix.Route {
		return apix.Route{Method: "GET", Pattern: pattern, Policy: policy, Handle: handle}
	}
	return []apix.Route{
		get("/v2/firmware/latest", latest, apix.Typed(decodeFirmware(firmwareLatest), u.firmware, encodeFirmware)),
		get("/v2/firmware/stable", firmware, apix.Typed(decodeFirmware(firmwareStable), u.firmware, encodeFirmware)),
		get("/v2/firmware/version", firmware, apix.Typed(decodeFirmware(firmwareVersion), u.firmware, encodeFirmware)),
		get("/v2/desktop/appcast.xml", live, apix.Typed(decodeAppcast, u.appcast, encodePage)),
		get("/v2/desktop/download/latest", live, apix.Typed(decodeDownloadLatest, u.download, encodePage)),
		get("/v2/desktop/download/beta", live, apix.Typed(decodeDownloadBeta, u.download, encodePage)),
		get("/v2/desktop/update-feed/windows", live, apix.Typed(decodeWindows, u.windowsFeed, encodeFeed)),
		get("/v2/desktop/download/windows", live, apix.Typed(decodeWindows, u.downloadWindows, encodePage)),
		get("/v2/desktop/previews/{slug}", desktop, apix.Typed(decodePreview(false), u.preview, encodePage)),
		get("/v2/desktop/previews/{slug}/{source_sha}", desktop, apix.Typed(decodePreview(true), u.preview, encodePage)),
		get("/v2/desktop/update-policy", desktop, apix.Typed(decodePolicy, u.policy, encodePolicy)),
		get("/v2/desktop/releases/{release_id}", admin, apix.Typed(decodeReleaseID, u.release, encodeObject)),
	}
}
