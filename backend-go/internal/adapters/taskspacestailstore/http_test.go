package taskspacestailstore

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"strings"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/taskspacestail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type peers struct {
	generation           int64
	change, repeat       bool
	submitted, exchanged int
	failure              error
	label                string
}

func (p *peers) Exchange(_ context.Context, _ apix.Call, owner, code, op string) (api.Integration, error) {
	if owner == "" || code != "valid" || op == "" {
		return api.Integration{}, errors.New("exchange")
	}
	p.exchanged++
	return api.Integration{Fields: map[string]string{"access_token": "private", "refresh_token": "refresh"}}, nil
}

func (*peers) Create(_ context.Context, _ apix.Call, v api.Integration, r api.Task, op string) (api.TaskResult, error) {
	if op == "" || v.Fields["access_token"] != "private" || *r.Title != "test" {
		return api.TaskResult{}, errors.New("create")
	}
	id := "remote-task"
	return api.TaskResult{Success: true, ID: &id}, nil
}

func (p *peers) List(_ context.Context, _ apix.Call, _ api.Integration, l api.Listing, _ string) (api.Page, error) {
	page := api.Page{Items: []api.Document{{"id": l.Parent + l.Offset}}, Status: 200}
	if l.Resource == "projects" && (l.Offset == "" || p.repeat) {
		page.More = true
		page.Offset = "next"
	}
	return page, nil
}

func (p *peers) Product(context.Context, apix.Call) (int64, bool, error) {
	return p.generation, true, nil
}

func (p *peers) Evaluate(_ context.Context, _ apix.Call, e api.Evaluation, g int64, op string) (api.Projection, error) {
	if op == "" || g != p.generation || e.Device == nil || *e.Device != "macos_abcdef12" {
		return api.Projection{}, errors.New("device")
	}
	if p.change {
		p.generation++
	}
	return api.Projection{ID: "projection"}, nil
}

func (*peers) Require(_ context.Context, _ apix.Call, feature string, byok bool) error {
	if (feature == "what_matters_now") != byok {
		return errors.New("compute policy")
	}
	return nil
}

func (p *peers) SubmitWrapped(_ context.Context, _ apix.Call, year int, op string) error {
	if year != 2025 || op == "" {
		return errors.New("submit")
	}
	p.submitted++
	return nil
}

func (*peers) Sweep(_ context.Context, c apix.Call, rows int, budget time.Duration, op string) (api.SweepCounts, error) {
	if c.Principal().Class != apix.AuthInternalOIDC || rows != 200 || budget != 50*time.Second || op == "" {
		return api.SweepCounts{}, errors.New("sweep")
	}
	return api.SweepCounts{Inspected: 3, Retried: 1}, nil
}

func (p *peers) Directory(_ context.Context, c apix.Call, sid string) (string, bool, error) {
	return p.label, c.Tenant() == sid, nil
}

func (p *peers) Snapshot(_ context.Context, _ apix.Call, q api.SnapshotQuery) (api.SnapshotPage, error) {
	page := api.SnapshotPage{Head: 17, Epoch: 2, Rows: []api.Document{{"doc": api.Document{"bin": []byte("a")}}}}
	if q.After == nil {
		page.Next = &api.Address{Entity: "note", ID: "二"}
	}
	return page, p.failure
}

func (p *peers) Mutate(_ context.Context, _ apix.Call, m api.Mutation) (api.MutationResult, error) {
	if m.Operation.Type == "delete" {
		return api.MutationResult{Conflict: "base_revision_mismatch"}, nil
	}
	if data, ok := m.Operation.Fields["bin"].([]byte); !ok || string(data) != "a" {
		return api.MutationResult{}, errors.New("bytes")
	}
	return api.MutationResult{Revision: 3, Seq: 17}, p.failure
}

func (p *peers) Acknowledge(_ context.Context, _ apix.Call, r api.Cursor) (api.CursorState, error) {
	return api.CursorState{Last: max(12, *r.Last), Head: 17, Epoch: 2}, p.failure
}

type gate struct{ docs *docstore.Store }

func (g gate) Status(ctx context.Context, uid string) (apix.Marker, error) {
	data, err := g.docs.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: data != nil, Status: data["wipe_status"]}, err
}

type fixture struct {
	store Store
	bench docstoretest.Bench
	uid   string
	kit   *apitest.Kit
	peers *peers
}

func open(t *testing.T) fixture {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	b := docstoretest.Open(t)
	s := Store{b.Store, redis, clock.Fixed{T: time.Date(2026, 1, 2, 12, 0, 0, 0, time.UTC)}}
	p := &peers{generation: 7, label: "cell1"}
	d := api.Dependencies{Store: s, State: s, BaseURL: "https://example.invalid/", ClientIDs: map[string]string{}, Providers: map[string]api.Provider{}, Wrapped: s, Compute: p, Recommendations: p, Sweep: p, Spaces: api.Spaces{Enabled: true, Cell: p, Limits: s, Secret: []byte(strings.Repeat("x", 32))}}
	for _, name := range []string{"asana", "clickup", "todoist", "google_tasks"} {
		d.ClientIDs[name] = "client"
		d.Providers[name] = p
	}
	kit := apitest.Open(t, api.Unit(d), apitest.Deps{Gate: gate{b.Store}, Limiter: s})
	return fixture{s, b, redistest.Unique(t, "tail-"), kit, p}
}

func (f fixture) request(t *testing.T, method, path, payload string, want int) string {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(payload))
	req.Header.Set("Content-Type", "application/json")
	if !strings.HasPrefix(path, "/v2/integrations/") {
		req.Header.Set("Authorization", apitest.Bearer(f.uid))
	}
	req.Header.Set("X-App-Platform", "macOS")
	req.Header.Set("X-Device-Id-Hash", "ABCDEF12")
	w := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(w, req)
	result := w.Body.String()
	if w.Code != want || strings.Contains(result, "private") {
		t.Fatalf("%s %s = %d %s, want %d", method, path, w.Code, result, want)
	}
	return result
}

func contains(t *testing.T, got, want string) {
	t.Helper()
	if !strings.Contains(got, want) {
		t.Fatalf("want %q in %s", want, got)
	}
}

func field(t *testing.T, raw, key string) string {
	t.Helper()
	var data api.Document
	if err := json.Unmarshal([]byte(raw), &data); err != nil {
		t.Fatal(err)
	}
	value, ok := data[key].(string)
	if !ok {
		t.Fatal(key, raw)
	}
	return value
}

func (f fixture) seed(t *testing.T, path string, fields api.Document) {
	t.Helper()
	if _, err := f.bench.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

const root = "/v1/task-integrations/"

func TestIntegrationLifecycle(t *testing.T) {
	t.Parallel()
	f := open(t)
	app := root + "asana"
	f.request(t, http.MethodPost, app+"/tasks", `{"title":"test"}`, 404)
	f.request(t, http.MethodPut, app, `{"project_gid":"old","user_gid":"keep"}`, 200)
	f.request(t, http.MethodGet, app+"/workspaces", "", 401)
	f.request(t, http.MethodPut, app, `{"access_token":"private","project_gid":null}`, 200)
	f.request(t, http.MethodPut, app, `{"access_token":null}`, 200)
	f.request(t, http.MethodPut, root+"default", `{"app_key":"asana"}`, 200)
	snap, err := f.bench.Raw.Doc("users/" + f.uid + "/task_integrations/asana").Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	data := snap.Data()
	if _, present := data["project_gid"]; present || data["user_gid"] != "keep" || data["created_at"] == nil {
		t.Fatal("bad merge")
	}
	f.request(t, http.MethodPost, app+"/tasks", `{"title":"test","due_date":"bad"}`, 400)
	contains(t, f.request(t, http.MethodPost, app+"/tasks", `{"title":"test","due_date":"2025-03-01"}`, 200), "remote-task")
	contains(t, f.request(t, http.MethodGet, app+"/workspaces", "", 200), "workspaces")
	contains(t, f.request(t, http.MethodGet, app+"/projects/ws", "", 200), "wsnext")
	f.peers.repeat = true
	f.request(t, http.MethodGet, app+"/projects/ws", "", 502)
	f.request(t, http.MethodPut, root+"clickup", `{"access_token":"private"}`, 200)
	for _, path := range []string{"teams", "spaces/team", "lists/space"} {
		contains(t, f.request(t, http.MethodGet, root+"clickup/"+path, "", 200), strings.Split(path, "/")[0])
	}
	if f.request(t, http.MethodDelete, app, "", 204) != "" {
		t.Fatal("delete returned body")
	}
	f.request(t, http.MethodDelete, app, "", 404)
	profile, err := f.bench.Raw.Doc("users/" + f.uid).Get(t.Context())
	if err != nil || profile.Data()["default_task_integration"] != nil {
		t.Fatal("default survived", err)
	}
}

func (f fixture) state(t *testing.T, app string) string {
	t.Helper()
	raw := f.request(t, http.MethodGet, root+app+"/oauth-url", "", 200)
	u, err := url.Parse(field(t, raw, "auth_url"))
	if err != nil {
		t.Fatal(err)
	}
	token := u.Query().Get("state")
	ttl, exists, expires, err := f.store.Redis.TTL(t.Context(), "oauth_state:"+token)
	if err != nil || !exists || !expires || ttl <= 0 || ttl > 10*time.Minute {
		t.Fatal("state ttl", ttl, err)
	}
	return token
}

func TestOAuth(t *testing.T) {
	t.Parallel()
	f := open(t)
	f.request(t, http.MethodGet, root+"other/oauth-url", "", 400)
	for _, app := range []string{"todoist", "asana", "google_tasks", "clickup"} {
		path := "/v2/integrations/" + strings.ReplaceAll(app, "_", "-") + "/callback"
		contains(t, f.request(t, http.MethodGet, path, "", 200), "missing_code")
		callback := path + "?code=valid&state=" + f.state(t, app)
		result := f.request(t, http.MethodGet, callback, "", 200)
		contains(t, result, "omi://"+app+"/callback?success=true")
		if (app == "asana" || app == "clickup") != strings.Contains(result, "requires_setup=true") {
			t.Fatal(result)
		}
		contains(t, f.request(t, http.MethodGet, callback, "", 200), "invalid_state")
		snap, err := f.bench.Raw.Doc("users/" + f.uid + "/task_integrations/" + app).Get(t.Context())
		if err != nil || snap.Data()["access_token"] != "private" {
			t.Fatal("credentials missing", err)
		}
	}
	contains(t, f.request(t, http.MethodGet, "/v2/integrations/asana/callback?code=valid&state="+f.state(t, "todoist"), "", 200), "invalid_state")
	if f.peers.exchanged != 4 {
		t.Fatal(f.peers.exchanged)
	}
}

func TestFencing(t *testing.T) {
	t.Parallel()
	f := open(t)
	state := f.state(t, "asana")
	f.seed(t, "account_deletions/"+f.uid, api.Document{"wipe_status": "pending"})
	f.request(t, http.MethodPut, root+"asana", "{}", 403)
	contains(t, f.request(t, http.MethodGet, "/v2/integrations/asana/callback?code=valid&state="+state, "", 200), "storage_failed")
	if f.peers.exchanged != 0 {
		t.Fatal("provider called after deletion")
	}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: f.uid}})
	if err := f.store.Save(t.Context(), call, "asana", api.Integration{}); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
	if _, err := f.store.Start(t.Context(), call, true); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
}

func TestRecommendationsAndSweep(t *testing.T) {
	t.Parallel()
	f := open(t)
	const path = "/v1/what-matters-now"
	contains(t, f.request(t, http.MethodGet, path+"?device_id=abcdef12", "", 200), "projection")
	f.request(t, http.MethodGet, path+"?device_id=other", "", 403)
	contains(t, f.request(t, http.MethodPost, path+"/evaluate", `{"material_hint":"m1","device_id":"macos_abcdef12"}`, 200), "projection")
	unbound := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path+"?device_id=another", nil)
	unbound.Header.Set("Authorization", apitest.Bearer(f.uid))
	rejected := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(rejected, unbound)
	if rejected.Code != 422 {
		t.Fatal(rejected.Code, rejected.Body)
	}
	f.peers.change = true
	f.request(t, http.MethodGet, path, "", 404)
	const sweep = "/v2/candidate-integrations/sweep"
	w := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sweep, nil))
	if w.Code != 403 {
		t.Fatal(w.Code)
	}
	contains(t, w.Body.String(), "Missing bearer token")
	contains(t, f.request(t, http.MethodPost, sweep, "", 403), "Invalid OIDC token")
	service := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sweep, nil)
	service.Header.Set("Authorization", "Bearer "+apitest.TestOIDCIdentity)
	accepted := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(accepted, service)
	if accepted.Code != 200 {
		t.Fatal(accepted.Code, accepted.Body)
	}
	contains(t, accepted.Body.String(), `"inspected":3`)
}

func TestWrapped(t *testing.T) {
	t.Parallel()
	const path = "/v1/wrapped/2025/generate"
	for _, tc := range []struct {
		state   string
		age     time.Duration
		message string
		calls   int
	}{
		{"", 0, "Starting", 1}, {"error", 0, "Starting", 1}, {"done", 0, "already generated", 0},
		{"processing", 15 * time.Minute, "already in progress", 0}, {"processing", 16 * time.Minute, "Restarting", 1},
	} {
		f := open(t)
		if tc.state != "" {
			f.seed(t, "users/"+f.uid+"/wrapped/2025", api.Document{"status": tc.state, "updated_at": f.store.Clock.Now().Add(-tc.age)})
		}
		contains(t, f.request(t, http.MethodPost, path, "", 200), tc.message)
		contains(t, f.request(t, http.MethodPost, path, "", 200), "already")
		f.request(t, http.MethodPost, path, "", 429)
		if f.peers.submitted != tc.calls {
			t.Fatal(tc.state, f.peers.submitted)
		}
	}
	f := open(t)
	f.request(t, http.MethodPost, "/v1/wrapped/2024/generate", "", 400)
}

func TestSpaces(t *testing.T) {
	t.Parallel()
	f := open(t)
	prefix := "/v1/spaces/" + f.uid + "/"
	path := prefix + "snapshot"
	first := f.request(t, http.MethodGet, path+"?since=7", "", 200)
	contains(t, first, `"$bytes":"YQ=="`)
	token := url.QueryEscape(field(t, first, "next_page_token"))
	contains(t, f.request(t, http.MethodGet, path+"?since=7&page_token="+token, "", 200), `"next_page_token":null`)
	f.request(t, http.MethodGet, path+"?since=8&page_token="+token, "", 422)
	for _, bucket := range []string{"snapshot:", "snapshot_page:"} {
		value, _, err := f.store.Redis.Get(t.Context(), "rl:spaces:"+bucket+f.uid)
		if err != nil || bucket == "snapshot:" && value != "2" || bucket == "snapshot_page:" && value != "1" {
			t.Fatal(bucket, value, err)
		}
	}
	f.request(t, http.MethodGet, "/v1/spaces/other/snapshot", "", 404)
	const base = `{"entity":"note","entity_id":"id","client_mutation_id":"m","base_revision":2,"operation":`
	contains(t, f.request(t, http.MethodPost, prefix+"mutations", base+`{"type":"patch","fields":{"bin":{"$bytes":"YQ=="}}}}`, 200), `"rev":3`)
	contains(t, f.request(t, http.MethodPost, prefix+"mutations", base+`{"type":"delete"}}`, 409), `"row":null`)
	contains(t, f.request(t, http.MethodPost, prefix+"cursors", `{"device_id":"dev","last_seq":2}`, 200), `"last_seq":12`)
	f.peers.failure = &api.CellError{Code: "cursor_below_floor", Boundary: 9, Epoch: 3}
	contains(t, f.request(t, http.MethodGet, path, "", 425), `"floor":9`)
	f.peers.label = "firestore"
	contains(t, f.request(t, http.MethodGet, path, "", 503), "space_not_cell_served")
	if err := f.store.Redis.SetEX(t.Context(), "rl:spaces:snapshot:"+f.uid, "30", time.Hour); err != nil {
		t.Fatal(err)
	}
	f.request(t, http.MethodGet, path+"?page_token=invalid", "", 429)
}

func TestSpaceBudgets(t *testing.T) {
	t.Parallel()
	f := open(t)
	prefix := "/v1/spaces/" + f.uid + "/"
	first := f.request(t, http.MethodGet, prefix+"snapshot", "", 200)
	token := url.QueryEscape(field(t, first, "next_page_token"))
	for _, tc := range []struct{ bucket, capacity, method, path string }{
		{"mutations", "120", http.MethodPost, "mutations"},
		{"cursors", "600", http.MethodPost, "cursors"},
		{"snapshot_page", "600", http.MethodGet, "snapshot?page_token=" + token},
	} {
		if err := f.store.Redis.SetEX(t.Context(), "rl:spaces:"+tc.bucket+":"+f.uid, tc.capacity, time.Minute); err != nil {
			t.Fatal(err)
		}
		contains(t, f.request(t, tc.method, prefix+tc.path, "", 429), "Rate limit exceeded")
	}
	f.request(t, http.MethodGet, prefix+"snapshot", "", 200)
}
