package stagedtasks

import (
	"context"
	"regexp"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const belowFloor apix.Reason = "screen_build_below_floor"

// Reasons lists the screen admission refusal recorded by the shell.
func Reasons() []apix.Reason { return []apix.Reason{belowFloor} }

type screenPolicy struct {
	MinimumBuild int
	Stopped      bool
}

func positiveBuild(s string) int {
	v, err := strconv.ParseInt(s, 10, 32)
	if err != nil || v <= 0 || strconv.FormatInt(v, 10) != s {
		return 0
	}
	return int(v)
}

var macAgent = regexp.MustCompile(`^(?:Omi|Omi%20Beta)/([0-9]+) CFNetwork/[0-9.]+ Darwin/[0-9.]+$`)

var appVersion = regexp.MustCompile(`^0\.([0-9]{1,3})\.([0-9]{1,3})$`)

func identifiedMacBuild(in apix.Input) int {
	present := func(key string) bool {
		return len(in.HeaderValues(key)) > 0
	}
	platform := strings.ToLower(in.Header("X-App-Platform"))
	if present("X-App-Platform") && platform != "macos" {
		return 0
	}
	ua := in.Header("User-Agent")
	agent := 0
	if len(ua) <= 256 {
		m := macAgent.FindStringSubmatch(ua)
		if m != nil {
			agent = positiveBuild(m[1])
		}
	}
	version := in.Header("X-App-Version")
	v := 0
	if m := appVersion.FindStringSubmatch(version); m != nil {
		minor, e1 := strconv.Atoi(m[1])
		patch, e2 := strconv.Atoi(m[2])
		if e1 != nil || e2 != nil {
			return 0
		}
		v = minor*1000 + patch
	}
	if raw := in.Header("X-App-Build"); present("X-App-Build") {
		build := positiveBuild(raw)
		if platform != "macos" || v != build || agent != 0 && agent != build || agent == 0 && strings.HasPrefix(strings.ToLower(ua), "omi") {
			return 0
		}
		return build
	}
	if present("X-App-Version") && agent != v {
		return 0
	}
	return agent
}

func (p screenPolicy) low(in apix.Input) bool {
	floor := p.MinimumBuild
	if floor <= 0 {
		floor = 12435
	}
	b := identifiedMacBuild(in)
	return b > 0 && b < floor
}

func buildBelowFloor() apix.Output {
	return apix.Output{Status: 409, Reason: belowFloor,
		Header: map[string]string{"X-Omi-Retryable": "false"},
		Body:   map[string]any{"detail": map[string]any{"error": "screen_task_build_below_floor"}}}
}

// ScreenAdmission binds only the lease poll, without constructing model clients.
func ScreenAdmission(eligible func(context.Context, apix.Call) bool, stop, floor, optin string) apix.Unit {
	p := screenPolicy{MinimumBuild: positiveBuild(strings.TrimSpace(floor))}
	switch strings.ToLower(strings.TrimSpace(stop)) {
	case "1", "true", "on":
		p.Stopped = true
	}
	switch strings.ToLower(strings.TrimSpace(optin)) {
	case "0", "false", "off", "no":
		eligible = nil
	}
	policy := apix.Policy{Headers: []string{"X-App-Platform", "X-App-Build", "X-App-Version", "User-Agent"},
		Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced,
		Effect: apix.EffectReadWithCache, AuthActivity: apix.AuthWithActivityHooks, Surface: apix.SurfaceFirstPartyApp,
		DataDomain: apix.DomainActionItems, Timeout: apix.TimeoutDefault, RateLimit: apix.NoRateLimit(), MaxBodyBytes: apix.BodyNone}
	return apix.Unit{Name: "screen-admission", Reasons: Reasons(), Routes: []apix.Route{
		{Method: "GET", Pattern: "/v1/screen-task/admission", Handle: p.admission(eligible), Policy: policy},
	}}
}

func (p screenPolicy) admission(eligible func(context.Context, apix.Call) bool) apix.HandlerFunc {
	return func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
		if !p.Stopped && p.low(in) {
			return buildBelowFloor(), nil
		}
		enabled := !p.Stopped && (eligible == nil || eligible(ctx, c))
		return apix.Output{Status: 200, Body: map[string]any{"enabled": enabled, "lease_seconds": 55}}, nil
	}
}
