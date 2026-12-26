package main

import (
	"bytes"
	"context"
	_ "embed"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"slices"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/telemetrystore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

// readOnlyActivityEnv turns on Python's activity recording on read-only routes: with it set
// to "on", a read-only route whose Python auth dependency records (python_activity.json)
// writes users/{uid} and users/{uid}/client_devices/{id} as Python does, under Python's
// Redis throttle. The prod chart cannot set it (deploy/apid/templates/apid.yaml passes only
// its listed env names), so turning it on is a chart change and a Firestore write grant.
const readOnlyActivityEnv = "APID_READONLY_ACTIVITY"

// pythonActivity is scripts/parity/python_activity.py's output: for every route apid
// declares, the Python auth dependency that records activity on it, or null.
//
//go:embed python_activity.json
var pythonActivity []byte

type pythonActivityRow struct {
	Method  string  `json:"method"`
	Path    string  `json:"path"`
	Python  string  `json:"python"`
	Records *string `json:"records"`
}

// pythonActivityByRoute reads each route's Python activity: "records", "none" or "absent".
func pythonActivityByRoute(raw []byte) (map[RouteKey]string, error) {
	activity := map[RouteKey]string{}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.DisallowUnknownFields()
	for d.More() {
		var row pythonActivityRow
		if err := d.Decode(&row); err != nil {
			return nil, fmt.Errorf("python_activity.json: %w", err)
		}
		switch {
		case row.Python == "absent":
			activity[RouteKey{row.Method, row.Path}] = "absent"
		case row.Records != nil:
			activity[RouteKey{row.Method, row.Path}] = "records"
		default:
			activity[RouteKey{row.Method, row.Path}] = "none"
		}
	}
	return activity, nil
}

// pythonRecords lists the routes on which Python records activity.
func pythonRecords(raw []byte) (map[RouteKey]bool, error) {
	activity, err := pythonActivityByRoute(raw)
	if err != nil {
		return nil, err
	}
	records := map[RouteKey]bool{}
	for key, what := range activity {
		if what == "records" {
			records[key] = true
		}
	}
	return records, nil
}

// readOnlyRecordingOn reports the switch: exactly "on", outside full mode.
func readOnlyRecordingOn(mode SelectionMode, getenv func(string) string) bool {
	return mode != ModeFull && getenv(readOnlyActivityEnv) == "on"
}

// readOnlyRecording returns apix's RecordsActivity predicate for read-only routes once the
// switch is on. It needs Firestore and Redis: without Redis Python's throttle would admit
// every request.
func (b *batch) readOnlyRecording() (func(method, pattern string) bool, error) {
	if b.docs == nil || b.redis == nil {
		return nil, errors.New(readOnlyActivityEnv + "=on requires Firestore and Redis")
	}
	records, err := pythonRecords(pythonActivity)
	if err != nil {
		return nil, err
	}
	return func(method, pattern string) bool { return records[RouteKey{method, pattern}] }, nil
}

// recordingEffects adds, for each selected read-only route that records, the activity
// effects writeEffects gives a listed write route, so the write meter counts them.
func recordingEffects(effects map[string][]writeacct.Effect, selected registry, records func(method, pattern string) bool) {
	if records == nil {
		return
	}
	for _, d := range selected {
		for _, r := range d.Declaration.Routes {
			route := r.Method + " " + r.Pattern
			if _, listed := effects[route]; listed || !d.readOnly(r) || !records(r.Method, r.Pattern) {
				continue
			}
			effects[route] = []writeacct.Effect{writeacct.ActivityUser, writeacct.ActivityDevice,
				writeacct.PrivacyToken, writeacct.PrivacyWindow}
		}
	}
}

// activityHook is the admission hook for AuthWithActivityHooks routes, and for read-only
// routes that record in Python when APID_READONLY_ACTIVITY is on (readOnly). Route-scoped
// serving records Python's platform and device activity with the same writer and Redis
// throttle keys the telemetry routes use. Without Redis the throttle would admit every
// request, so there is no hook and such a route does not mount. The local full-mode
// proof only counts admissions, persisting no user hints.
func (b *batch) activityHook(mode SelectionMode, readOnly bool) apix.ActivityHook {
	switch {
	case (mode == ModeRoutes || readOnly) && b.docs != nil && b.redis != nil:
		activity := usernotificationstore.NewActivity(usernotificationstore.New(b.docs), b.redis, clock.System{}, slog.Default())
		return func(ctx context.Context, a apix.Activity) {
			if client, ok := telemetrystore.ClientActivity(a.AppPlatform, a.DeviceIDHash, a.AppVersion); ok {
				activity.Record(ctx, admitted{ctx.Err, a.Tenant}, client)
			}
		}
	case mode == ModeFull && os.Getenv("FIRESTORE_EMULATOR_HOST") != "":
		counter := prometheus.NewCounter(prometheus.CounterOpts{Name: "omi_apid_emulator_activity_total", Help: "Activity admissions in the local full-mode proof."})
		b.metrics.MustRegister(counter)
		return func(context.Context, apix.Activity) { counter.Inc() }
	}
	return nil
}

// writeEffects lists what each listed route writes, primary effect first. First-party routes
// record activity, which may create users/{uid} and so rotate its batch privacy token.
func writeEffects(routes map[RouteKey]bool) map[string][]writeacct.Effect {
	own := map[string][]writeacct.Effect{
		"POST /v1/users/desktop-usage/daily": {writeacct.UsageRow, writeacct.TZSeed, writeacct.TZHint},
		"PATCH /v1/users/geolocation":        {writeacct.Geolocation},
		"PATCH /v1/users/onboarding":         {writeacct.Onboarding},
	}
	effects := make(map[string][]writeacct.Effect, len(routes))
	for key := range routes {
		route := key.Method + " " + key.Pattern
		if route == "GET /v1/dev/user/conversations" {
			effects[route] = []writeacct.Effect{writeacct.DeveloperCredential}
			continue
		}
		effects[route] = append(slices.Clone(own[route]),
			writeacct.ActivityUser, writeacct.ActivityDevice, writeacct.PrivacyToken, writeacct.PrivacyWindow)
	}
	return effects
}

// admitted is an admitted request's liveness for the activity hook, which runs before
// the handler and so has no apix.Call. err is the request context's Err.
type admitted struct {
	err    func() error
	tenant string
}

func (a admitted) Err() error     { return a.err() }
func (a admitted) Tenant() string { return a.tenant }
