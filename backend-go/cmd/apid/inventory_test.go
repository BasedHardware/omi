package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"regexp"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/api/authsession"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"

	authrules "github.com/BasedHardware/omi/backend-go/internal/api/authsession/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Exercise both the complete ServeMux pattern set and the actual selected
// server. In particular a side-effecting GET must not be registered just
// because its method looks safe.
func TestReadOnlyInventory(t *testing.T) {
	all := inventory()
	reg := registeredUnits()
	if len(all) != 23 {
		t.Fatalf("inventory=%d read-only=%d", len(all), len(reg))
	}
	mux := http.NewServeMux()
	counts := make(map[apix.Effect]int)
	var gets int
	server := mountedReads(t, reg)
	pathParam := regexp.MustCompile(`\{[^}]+\}`)
	for _, u := range all {
		for _, r := range u.Routes {
			key := r.Method + " " + r.Pattern
			// ServeMux rejects ambiguous overlaps as well as exact duplicates.
			mux.HandleFunc(key, http.NotFound)
			counts[r.Policy.Effect]++
			if r.Method == http.MethodGet && r.Policy.Effect != apix.EffectPureRead {
				gets++
			}
			path := pathParam.ReplaceAllString(strings.ReplaceAll(r.Pattern, "{$}", ""), "2025")
			req := httptest.NewRequestWithContext(t.Context(), r.Method, path, http.NoBody)
			w := httptest.NewRecorder()
			server.ServeHTTP(w, req)
			if (req.Pattern == key) != (r.Policy.Effect == apix.EffectPureRead) {
				t.Errorf("%s effect %d matched %q", key, r.Policy.Effect, req.Pattern)
			}
			if r.Policy.Effect == apix.EffectPureRead && w.Code >= 500 {
				t.Errorf("%s returned %d %s", key, w.Code, w.Body.String())
			}
			if path == "/v1/candidates/control" && !strings.Contains(w.Body.String(), `"account_generation":7`) {
				t.Errorf("candidate read failed: %s", w.Body.String())
			}
		}
	}
	if len(counts) != 3 || counts[apix.EffectPureRead] != 125 || counts[apix.EffectReadWithCache] != 17 || counts[apix.EffectMutation] != 116 || gets != 30 {
		t.Fatalf("effect counts=%v excluded GETs=%d", counts, gets)
	}
}

type proofAuth struct{}

func (proofAuth) Authenticate(_ context.Context, class apix.AuthClass, _ apix.Input) (apix.Principal, *apix.Error) {
	p := apix.Principal{Class: class}
	if class != apix.AuthAdminKey {
		p.Tenant = "proof"
	}
	return p, nil
}

func mountedReads(t *testing.T, reg registry) http.Handler {
	t.Helper()
	var names []string
	for _, d := range reg {
		if d.Mode != ModeReadOnly {
			t.Fatalf("%s requires full wiring", d.Declaration.Name)
		}
		names = append(names, d.Declaration.Name)
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser] = proofAuth{}
	auth[apix.AuthAdminKeyUID] = proofAuth{}
	auth[apix.AuthAdminKey] = proofAuth{}
	var writes int
	// A full-only descriptor with a pure GET still cannot be constructed.
	reg = append(reg, sample("requires-writer", ModeFull, apix.EffectPureRead, &writes))
	s := selectionServerWithAuth(t, auth)
	if err := reg.mount(t.Context(), s, ModeReadOnly, names); err != nil {
		t.Fatal(err)
	}
	if writes != 0 {
		t.Fatal("constructed a writer during read-only selection")
	}
	return s.Handler()
}

// Add the mutation-only families and optional write extensions solely
// for the complete inventory check. Never pass them to the registry.
func inventory() []apix.Unit {
	c := clock.System{}
	units := []apix.Unit{
		authsession.Unit(authsession.Ports{
			Store:     struct{ authsession.Store }{},
			Providers: struct{ authsession.Providers }{},
			Identity:  struct{ authsession.Identity }{},
			Minter:    struct{ authsession.Minter }{},
			Referrals: struct{ authsession.Referrals }{},
			IDs:       struct{ authsession.IDs }{},
			Dev:       struct{ authsession.DevIdentity }{},
			Clock:     c,
			Schemes:   authrules.DefaultSchemes(),
		}),
		pilot.Unit(struct{ pilot.Store }{}),
		usernotifications.Unit(struct {
			usernotifications.SettingsStore
		}{}, struct {
			usernotifications.RegistrationStore
		}{}, struct {
			usernotifications.ClientActivityStore
		}{}),
	}
	for _, source := range readSources() {
		u := source()
		switch u.Name {
		case "action-items":
			u = actionItemUnit(c)
		case "telemetry":
			u = telemetryUnit(c)
		case "updates":
			u = updatesUnit(c)
		case "staged-tasks":
			u = checked(stagedtasks.WithResolution(u, struct{ stagedtasks.ResolutionStore }{}))
		case "workstreams":
			ports := workstreamPorts()
			ports.Workstreams = struct{ workstreams.WorkstreamStore }{}
			ports.Association = struct{ workstreams.AssociationIndex }{}
			u = workstreams.Unit(ports, c)
		}
		units = append(units, u)
	}
	return units
}

// These three mixed constructors validate the presence of every port.
// An empty embedded interface supplies the method set for excluded routes
// without constructing a writer. No such method can serve a selected read.

func actionItemUnit(c clock.Clock) apix.Unit {
	return checked(actionitems.Unit(actionitems.Ports{
		Reader:        actionitemsReads{},
		Conversations: actionitemsReads{},
		Writer:        struct{ actionitems.Writer }{},
		Cache:         struct{ actionitems.PageCache }{},
		Shares:        actionitemsReads{},
		Search:        actionitemsReads{},
		Directory:     struct{ actionitems.Directory }{},
		Throttle:      struct{ actionitems.Throttle }{},
		Links:         struct{ actionitems.Links }{},
	}, actionitems.Config{
		Clock: c, ShareBaseURL: actionitems.DefaultShareBaseURL,
		ListBudget: actionitems.DefaultListBudget, ListMaxDocuments: actionitems.DefaultListMaxDocuments,
	}))
}

func telemetryUnit(c clock.Clock) apix.Unit {
	return checked(telemetry.Unit(telemetry.Ports{
		Batches:           struct{ telemetry.Batches }{},
		Aggregates:        telemetryReads{},
		Operations:        struct{ telemetry.Operations }{},
		FleetLimiter:      struct{ telemetry.FleetLimiter }{},
		Metrics:           telemetryReads{},
		Feedback:          struct{ telemetry.Feedback }{},
		FeedbackActivity:  func(context.Context, apix.Call, string, string, string) { panic("unexpected feedback activity") },
		ProductEvents:     struct{ telemetry.ProductEvents }{},
		CSAT:              struct{ telemetry.CSAT }{},
		Preferences:       struct{ telemetry.Preferences }{},
		Announcements:     telemetryReads{},
		AnnouncementAdmin: telemetryReads{},
		Notices:           struct{ telemetry.Notices }{},
	}, telemetry.Config{}, c))
}

func updatesUnit(c clock.Clock) apix.Unit {
	return checked(updates.Unit(updates.Ports{
		Registry: updatesReads{},
		Releases: struct{ updates.Releases }{},
		Pointers: struct{ updates.Pointers }{},
		Previews: updatesReads{},
		Policies: updatesReads{},
		Notices:  noNotices{},
		Clock:    c,
		Mode:     updates.PointersPrimary,
	}))
}
