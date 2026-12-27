package main

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The units the prod canary may load read-only (deploy/apid/templates/apid.yaml).
var readOnlyUnits = []string{"action-items", "appscatalog", "chat-sessions", "conversations", "desktop", "edge",
	"entitlements", "folders", "goals", "insights", "mcp-hosted", "memories", "review", "screen-frames", "staged-tasks",
	"synchttp-held-manifest", "telemetry", "updates", "user-content", "users"}

const w1File = "../../deploy/apid/routes/w1.txt"

func w1Routes(t *testing.T) map[RouteKey]bool {
	t.Helper()
	data, err := os.ReadFile(w1File)
	if err != nil {
		t.Fatal(err)
	}
	routes, err := parseRoutes(string(data))
	if err != nil {
		t.Fatal(err)
	}
	return routes
}

func dumpRows(t *testing.T, reg registry, mode SelectionMode, writes map[RouteKey]bool) []manifestRoute {
	t.Helper()
	var out bytes.Buffer
	if err := reg.dumpRoutes(&out, mode, readOnlyUnits, writes); err != nil {
		t.Fatal(err)
	}
	var rows []manifestRoute
	if err := json.Unmarshal(out.Bytes(), &rows); err != nil {
		t.Fatal(err)
	}
	return rows
}

// The W1 list makes exactly its six routes writable and changes nothing else that the
// read-only canary serves.
func TestW1RouteScopedInventory(t *testing.T) {
	reg := registeredUnits()
	writes := w1Routes(t)
	if len(writes) != 6 {
		t.Fatalf("W1 lists %d routes", len(writes))
	}
	readOnly, scoped := dumpRows(t, reg, ModeReadOnly, nil), dumpRows(t, reg, ModeRoutes, writes)
	if len(readOnly) != len(scoped) {
		t.Fatalf("%d rows read-only, %d route-scoped", len(readOnly), len(scoped))
	}
	writable := 0
	for i, row := range scoped {
		listed := writes[RouteKey{row.Method, row.Path}]
		want := readOnly[i]
		if listed {
			want.Mountable, want.Writable = true, true
			writable++
		}
		if row != want {
			t.Errorf("row %+v, want %+v", row, want)
		}
	}
	if writable != len(writes) {
		t.Fatalf("%d writable rows for %d listed routes", writable, len(writes))
	}
}

func TestParseRoutes(t *testing.T) {
	got, err := parseRoutes("# comment\n\n  PATCH /v1/users/onboarding \nGET /x\n")
	if err != nil || len(got) != 2 || !got[RouteKey{"PATCH", "/v1/users/onboarding"}] || !got[RouteKey{"GET", "/x"}] {
		t.Fatalf("got %v, %v", got, err)
	}
	for _, text := range []string{"", "# only\n", "GET\n", "GET /x extra\n", "get /x\n", "GET x\n", "GET /x\nGET /x\n"} {
		if _, err := parseRoutes(text); err == nil {
			t.Errorf("accepted %q", text)
		}
	}
}

func TestRouteScopedOptions(t *testing.T) {
	file := filepath.Join(t.TempDir(), "routes.txt")
	if err := os.WriteFile(file, []byte("POST /m/write\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	routes := "--routes=" + file
	for _, args := range [][]string{
		{"--mode=routes", "--allowlist=m", routes},
		{"--mode=routes", "--allowlist=m", routes, "--listen=0.0.0.0:8080"},
		{"--dump-routes", "--mode=routes", "--allowlist=m", routes},
		{"--mode=routes", "--allowlist=m", routes, "--ops-listen=0.0.0.0:9090"},
	} {
		if _, err := parseArgs(args); err != nil {
			t.Errorf("%v: %v", args, err)
		}
	}
	for _, args := range [][]string{
		{"--mode=routes", "--allowlist=m"},
		{"--mode=read-only", "--allowlist=m", routes},
		{"--mode=routes", routes},
		{"--dump-routes", routes},
		{"--mode=routes", "--allowlist=m", routes, routes},
		{"--mode=routes", "--allowlist=m", "--routes=" + file + ".missing"},
		{"--mode=all", "--allowlist=m", "--listen=0.0.0.0:8080"},
		{"--mode=all", "--allowlist=m", "--ops-listen=0.0.0.0:9090"},
		{"--mode=routes", "--allowlist=m", routes, "--ops-listen=10.0.0.1:9090"},
	} {
		if _, err := parseArgs(args); err == nil {
			t.Errorf("accepted %v", args)
		}
	}
	// --rate-limit-boost and --mode=routes parse together; each refuses as it does alone.
	w1 := []string{"--mode=routes", "--allowlist=m", routes, "--ops-listen=0.0.0.0:9090"}
	if opt, err := parseArgs(append(w1, "--rate-limit-boost=100")); err != nil || opt.boost != 100 || len(opt.writes) != 1 || opt.ops != "0.0.0.0:9090" {
		t.Errorf("routes with boost: %+v %v", opt, err)
	}
	if _, err := parseArgs(append(w1, "--rate-limit-boost=1000001")); err == nil || !strings.Contains(err.Error(), "ceiling of 1e+06") {
		t.Errorf("routes with an over-ceiling boost: %v", err)
	}
	if _, err := parseArgs([]string{"--mode=routes", "--allowlist=m", "--rate-limit-boost=100"}); err == nil || !strings.Contains(err.Error(), "--mode=routes requires --routes") {
		t.Errorf("boost without a routes file: %v", err)
	}
}

// mixedSample is a unit with a read, a listed write and an unlisted write, each on its own
// path, plus its read-only projection, as mixed() builds them.
func mixedSample(built *int) UnitDescriptor {
	routes := sample("m", ModeFull, apix.EffectPureRead, built).Declaration.Routes
	read := routes[0]
	read.Pattern = "/m/read"
	write := read
	write.Method, write.Pattern, write.Policy.Effect = http.MethodPost, "/m/write", apix.EffectMutation
	other := write
	other.Method, other.Pattern = http.MethodPut, "/m/other"
	bindAll := func(rs ...apix.Route) func(*batch) (map[RouteKey]Binding, error) {
		return func(*batch) (map[RouteKey]Binding, error) {
			(*built)++
			out := make(map[RouteKey]Binding, len(rs))
			for _, r := range rs {
				out[RouteKey{r.Method, r.Pattern}] = Binding{Handle: func(_ context.Context, _ apix.Call, _ apix.Input) (apix.Output, error) {
					return apix.Output{Status: http.StatusNoContent}, nil
				}}
			}
			return out, nil
		}
	}
	reads := UnitDescriptor{Mode: ModeReadOnly, Declaration: apix.Unit{Name: "m", Reasons: []apix.Reason{"sample_missing"}, Routes: []apix.Route{read}}, Build: bindAll(read)}
	return UnitDescriptor{Mode: ModeFull, Reads: &reads,
		Declaration: apix.Unit{Name: "m", Reasons: []apix.Reason{"sample_missing"}, Routes: []apix.Route{read, write, other}},
		Build:       bindAll(read, write, other)}
}

func TestRouteScopedMount(t *testing.T) {
	var builds int
	reg := registry{mixedSample(&builds), sample("read", ModeReadOnly, apix.EffectPureRead, &builds)}
	for _, tc := range []struct {
		writes map[RouteKey]bool
		want   map[string]int
	}{
		{map[RouteKey]bool{{"POST", "/m/write"}: true}, map[string]int{"GET /m/read": 204, "POST /m/write": 204, "PUT /m/other": 404, "GET /sample/read": 204}},
		{map[RouteKey]bool{{"GET", "/sample/read"}: true}, map[string]int{"GET /m/read": 204, "POST /m/write": 404, "PUT /m/other": 404, "GET /sample/read": 204}},
	} {
		s := selectionServer(t)
		if err := reg.mount(&batch{}, s, ModeRoutes, []string{"m", "read"}, tc.writes); err != nil {
			t.Fatal(err)
		}
		for route, want := range tc.want {
			method, path, _ := strings.Cut(route, " ")
			w := httptest.NewRecorder()
			s.Handler().ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), method, path, http.NoBody))
			if w.Code != want {
				t.Errorf("%v %s: got %d, want %d", tc.writes, route, w.Code, want)
			}
		}
	}
}

func TestRouteScopedRefusals(t *testing.T) {
	var builds int
	deletion := sample("deletion", ModeFull, apix.EffectMutation, &builds)
	deletion.Declaration.Routes[0].Method = http.MethodDelete
	full := sample("full", ModeFull, apix.EffectMutation, &builds)
	reg := registry{mixedSample(&builds), deletion, full}
	write := map[RouteKey]bool{{"POST", "/m/write"}: true}
	for _, tc := range []struct {
		names  []string
		writes map[RouteKey]bool
	}{
		{[]string{"m", "pilot"}, map[RouteKey]bool{{"POST", "/sample/pilot"}: true}},
		{[]string{"m", "deletion"}, map[RouteKey]bool{{"DELETE", "/sample/deletion"}: true}},
		{[]string{"m"}, map[RouteKey]bool{{"POST", "/m/write"}: true, {"POST", "/m/missing"}: true}},
		{[]string{"m"}, map[RouteKey]bool{{"GET", "/sample/full"}: true}},
		{[]string{"m", "full"}, write},
		{[]string{"m"}, nil},
	} {
		if _, err := reg.resolveRoutes(ModeRoutes, tc.names, tc.writes); err == nil {
			t.Errorf("accepted %v %v", tc.names, tc.writes)
		}
	}
	if _, err := reg.resolveRoutes(ModeReadOnly, []string{"m"}, write); err == nil {
		t.Error("read-only accepted a route list")
	}
	if builds != 0 {
		t.Fatalf("constructed %d units", builds)
	}
	// A listed route that records activity needs the production hook; the test server has none.
	hooked := mixedSample(&builds)
	p := &hooked.Declaration.Routes[1].Policy
	p.Auth, p.Deletion, p.AuthActivity = []apix.AuthClass{apix.AuthFirebaseUser}, apix.GateEnforced, apix.AuthWithActivityHooks
	err := registry{hooked}.mount(&batch{}, selectionServer(t), ModeRoutes, []string{"m"}, write)
	if err == nil || !strings.Contains(err.Error(), "ActivityHook") {
		t.Fatalf("mounted an activity route without a hook: %v", err)
	}
}

// Until Go knows Python's rule for recaps with a deleted source, a recap request has to stay on Python.
func TestNoServerStartsWithARecapRoute(t *testing.T) {
	reg := registeredUnits()
	// The developer unit isn't registered yet. The first to register it meets the same refusal.
	developer := sample("developer", ModeFull, apix.EffectMutation, new(int))
	one := developer.Declaration.Routes[0]
	one.Pattern = "/v1/dev/user/daily-summaries"
	each := one
	each.Pattern += "/{summary_id}"
	developer.Declaration.Routes = []apix.Route{one, each}
	reg = append(reg, developer)

	recaps := 0
	for _, d := range reg {
		for _, r := range d.Declaration.Routes {
			// The shared link has the rule, and a DELETE is never served (narrow).
			if !strings.Contains(r.Pattern, "/user") || !strings.Contains(r.Pattern, "/daily-summaries") || r.Method == http.MethodDelete {
				continue
			}
			recaps++
			listed := map[RouteKey]bool{{r.Method, r.Pattern}: true}
			// The rollout plan reads this list, so it can't send the route here either.
			err := reg.dumpRoutes(&bytes.Buffer{}, ModeRoutes, []string{d.Declaration.Name}, listed)
			if err == nil || !strings.Contains(err.Error(), "stays on Python") {
				t.Errorf("started with %s %s: %v", r.Method, r.Pattern, err)
			}
		}
	}
	if recaps != 6 {
		t.Errorf("found %d recap routes", recaps)
	}
	read := sample("recap", ModeReadOnly, apix.EffectPureRead, new(int))
	read.Declaration.Routes[0].Pattern = "/v1/users/daily-summaries"
	if _, err := (registry{read}).resolve(ModeReadOnly, []string{"recap"}); err == nil || !strings.Contains(err.Error(), "stays on Python") {
		t.Errorf("read-only started with a recap route: %v", err)
	}
}
