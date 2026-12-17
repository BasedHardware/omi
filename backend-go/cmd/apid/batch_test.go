package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache/deletionmarkercachetest"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/githubreleases"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const batchUnits = "--allowlist=edge,updates,appscatalog,desktop"

func TestBatchManifest(t *testing.T) {
	dump := func(units string) []byte {
		t.Helper()
		var out bytes.Buffer
		if err := run(t.Context(), []string{"--dump-routes", "--mode=read-only", units}, &out, registeredUnits()); err != nil {
			t.Fatal(err)
		}
		return out.Bytes()
	}
	data := dump(batchUnits)
	if !bytes.Equal(data, dump("--allowlist=desktop,appscatalog,updates,edge")) {
		t.Fatal("selection order changed manifest")
	}
	var rows []manifestRoute
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&rows); err != nil {
		t.Fatal(err)
	}
	counts := map[string]int{}
	effects := map[string]int{}
	seen := map[RouteKey]bool{}
	prev := ""
	for _, r := range rows {
		key := RouteKey{r.Method, r.Path}
		sortKey := r.Unit + " " + r.Method + " " + r.Path
		if !r.Mountable || seen[key] || sortKey <= prev {
			t.Fatalf("invalid row %+v", r)
		}
		prev = sortKey
		seen[key] = true
		counts[r.Unit]++
		effects[r.Effect]++
	}
	if len(rows) != 50 || counts["edge"] != 16 || counts["appscatalog"] != 15 || counts["desktop"] != 7 || counts["updates"] != 12 || effects["pure_read"] != 33 || effects["read_with_cache"] != 17 {
		t.Fatalf("units %v effects %v", counts, effects)
	}
}

func TestBatchRejectsBeforeBoot(t *testing.T) {
	for _, args := range [][]string{{"--mode=read-only"}, {"--mode=read-only", "--allowlist=edge,unknown"}, {"--mode=read-only", "--allowlist=edge", "--allowlist=edge"}, {"--mode=read-only", "--allowlist=edge,edge"},
		{"--dump-routes", "--ops-listen=127.0.0.1:0"},
		{"--mode=read-only", batchUnits, "--ops-listen=10.0.0.1:9090"}} {
		if err := run(t.Context(), args, io.Discard, registeredUnits()); err == nil {
			t.Fatalf("accepted %v", args)
		}
	}
	for _, effect := range []apix.Effect{apix.EffectMutation, apix.EffectReadWithCache} {
		reg := registeredUnits()
		i := slices.IndexFunc(reg, func(d UnitDescriptor) bool { return d.Declaration.Name == "edge" })
		r := &reg[i].Declaration.Routes[0]
		r.Policy.Effect = effect
		if effect == apix.EffectMutation {
			reg[i].CacheReads[RouteKey{r.Method, r.Pattern}] = true
		}
		if _, err := reg.resolve(ModeReadOnly, []string{"edge"}); err == nil {
			t.Fatalf("accepted effect %v", effect)
		}
	}
}

func TestBatchRepairsPersistentCounter(t *testing.T) {
	b := &batch{redis: redistest.Open(t, os.Getenv)}
	limit := apix.RateLimit{Name: "test", Window: time.Minute, Max: 10}
	key := redistest.Unique(t, "apid-")
	counter := "rl:" + limit.Name + ":" + key
	ctx := t.Context()
	if _, err := b.Take(ctx, limit, key); err != nil {
		t.Fatal(err)
	}
	if v, err := b.redis.Do(ctx, "PERSIST", counter); err != nil || v.Int != 1 {
		t.Fatalf("PERSIST = %d, %v", v.Int, err)
	}
	got, err := b.Take(ctx, limit, key)
	if err != nil || got.Current != 2 || got.TTLSeconds <= 0 || got.TTLSeconds > 60 {
		t.Fatalf("second Take = %+v, %v", got, err)
	}
	if ttl, err := b.redis.Do(ctx, "TTL", counter); err != nil || ttl.Int <= 0 {
		t.Fatalf("repaired TTL = %d, %v", ttl.Int, err)
	}
}

func TestBatchHTTP(t *testing.T) {
	t.Setenv("OMI_BACKEND_RELEASE_SHA", "fallback")
	t.Setenv("OMI_DESKTOP_BACKEND_RELEASE_CHANNEL", "prod")
	t.Setenv("OMI_DESKTOP_BACKEND_RELEASE_SHA", "desktop")
	t.Setenv("GITHUB_TOKEN", "test-token")
	t.Run("authenticated", func(t *testing.T) {
		testBatchHTTP(t, []string{"Bearer test-token"}, "desktop")
	})
	t.Run("anonymous", func(t *testing.T) {
		for _, key := range []string{"GITHUB_TOKEN", "OMI_DESKTOP_BACKEND_RELEASE_SHA"} {
			if err := os.Unsetenv(key); err != nil {
				t.Fatal(err)
			}
		}
		testBatchHTTP(t, nil, "fallback")
	})
}

func testBatchHTTP(t *testing.T, wantAuth []string, wantSHA string) {
	t.Helper()
	bench := docstoretest.Open(t)
	redis := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(redis.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", redis.Password)
	admin := redistest.Unique(t, "test-")
	t.Setenv("ADMIN_KEY", admin)
	t.Setenv("ADMIN_KEY_AUTH_ENABLED", "true")
	t.Setenv("OMI_PLUGIN_TRANSPORT_JSON", "")
	ref := bench.Raw.Doc("desktop_update_policy/current")
	t.Setenv("FIRESTORE_PROJECT", strings.Split(ref.Path, "/")[1])
	if _, err = ref.Set(t.Context(), map[string]any{"id": "batch-proof", "active": true, "severity": "banner"}); err != nil {
		t.Fatal(err)
	}
	t.Setenv("OMI_FLAGS_FIRESTORE_PROJECT", os.Getenv("FIRESTORE_PROJECT"))
	t.Setenv("OMI_FLAGS_FIRESTORE_DATABASE", "")
	uid := redistest.Unique(t, "viewer-")
	id := redistest.Unique(t, "private-")
	for path, data := range map[string]map[string]any{
		"omi_flags_meta/state":  {"version": 7},
		"omi_flags/batch-proof": {"active": true, "rollout_percentage": 100, "surfaces": []string{"mobile"}},
		"plugins_data/" + id:    {"id": id, "uid": uid, "private": true, "approved": false, "name": "Private proof", "author": "Author", "category": "other", "description": "Proof", "image": "https://example.test/a.png", "capabilities": []string{"chat"}},
	} {
		if _, err = bench.Raw.Doc(path).Set(t.Context(), data); err != nil {
			t.Fatal(err)
		}
	}
	var calls atomic.Int32
	github := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/repos/BasedHardware/omi/releases" || !slices.Equal(r.Header.Values("Authorization"), wantAuth) {
			t.Error("unexpected GitHub request")
			http.Error(w, "", http.StatusBadRequest)
			return
		}
		calls.Add(1)
		w.Header().Set("Content-Type", "application/json")
		if _, writeErr := io.WriteString(w, `[{"tag_name":"Omi_CV1_v3.0.21","draft":false,"prerelease":false,"published_at":"2026-12-01T10:00:00Z","body":"<!-- KEY_VALUE_START\nrelease_firmware_version: v3.0.21\nKEY_VALUE_END -->","assets":[{"name":"cv1-ota.zip","browser_download_url":"https://example.test/cv1-ota.zip"}]}]`); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	t.Cleanup(github.Close)
	b := &batch{githubConfig: githubreleases.Config{Base: github.URL}, namespace: redistest.Unique(t, "apid-")}
	api, ops := startBatch(t, b)
	base := "http://" + api.String()
	client := &http.Client{Timeout: 5 * time.Second}
	defer client.CloseIdleConnections()
	for _, path := range []string{"/healthz", "/readyz"} {
		apidRequest(t, client, "GET", "http://"+ops.String()+path, "", 200)
	}
	body := apidRequest(t, client, "GET", base+"/health", "", 200)
	var health map[string]any
	if err := json.Unmarshal(body, &health); err != nil || health["backend_release_sha"] != wantSHA || health["backend_release_channel"] != "prod" {
		t.Errorf("unexpected desktop health: %s", body)
	}
	const stable = "/v2/firmware/stable?device_model=Omi+CV+1"
	for _, tc := range []struct{ path, want string }{
		{"/v1/health", `"status":"ok"`}, {"/ready", `"status":"ready"`}, {"/v1/app-categories", "Conversation Analysis"},
		{"/v2/desktop/update-policy", "batch-proof"}, {stable, "v3.0.21"}, {stable, "v3.0.21"},
	} {
		body := apidRequest(t, client, "GET", base+tc.path, "", 200)
		if !bytes.Contains(body, []byte(tc.want)) {
			t.Errorf("%s: %s", tc.path, body)
		}
	}
	if calls.Load() != 1 {
		t.Errorf("GitHub calls %d, want one cache fill", calls.Load())
	}
	flags := apidRequest(t, client, "GET", base+"/v1/flags?surface=mobile", admin+uid, 200)
	if !bytes.Contains(flags, []byte(`"version":7`)) || !bytes.Contains(flags, []byte(`"key":"batch-proof","enabled":true`)) {
		t.Fatalf("flags: %s", flags)
	}
	detail := base + "/v1/apps/" + id
	if body := apidRequest(t, client, "GET", detail, admin+uid, 200); !bytes.Contains(body, []byte("Private proof")) {
		t.Fatalf("owner: %s", body)
	}
	if body := apidRequest(t, client, "GET", detail, admin+redistest.Unique(t, "other-"), 404); bytes.Contains(body, []byte("Private proof")) {
		t.Fatal("private app leaked")
	}
	const feed = "/v1/proactivity/feed"
	apidRequest(t, client, "GET", base+feed, admin+uid, 200)
	deletionmarkercachetest.Mark(t, redistest.Open(t, os.Getenv), bench, uid, map[string]any{"wipe_status": "running"})
	apidRequest(t, client, "GET", base+feed, admin+uid, 403)
	// backend/utils/other/endpoints.py distinguishes absent and invalid credentials.
	for token, detail := range map[string]string{"": "Authorization header not found", "malformed": "Invalid authorization token"} {
		body := apidRequest(t, client, "GET", base+"/v1/apps", token, 401)
		if string(bytes.TrimSpace(body)) != `{"detail":"`+detail+`"}` {
			t.Errorf("unexpected authorization refusal: %s", body)
		}
	}
	apidRequest(t, client, "GET", base+"/v1/candidates/control", "", 404)
	apidRequest(t, client, "POST", base+"/v1/apps", "", 405)
	apidRequest(t, client, "DELETE", base+"/v1/apps/example", "", 405)
}

func startBatch(t *testing.T, b *batch) (net.Addr, net.Addr) {
	t.Helper()
	return startSelected(t, b, "read-only", batchUnits)
}

func startSelected(t *testing.T, b *batch, mode, units string) (net.Addr, net.Addr) {
	t.Helper()
	opt, err := parseArgs([]string{"--mode=" + mode, units, "--listen=127.0.0.1:0", "--ops-listen=127.0.0.1:0"})
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithCancel(t.Context())
	done := make(chan error, 1)
	type addresses struct{ api, ops net.Addr }
	ready := make(chan addresses, 1)
	go func() {
		defer close(done)
		done <- b.serve(ctx, opt, registeredUnits(), func(api, ops net.Addr) error {
			ready <- addresses{api, ops}
			return nil
		})
	}()
	t.Cleanup(func() {
		cancel()
		if e := <-done; e != nil {
			t.Error(e)
		}
	})
	select {
	case a := <-ready:
		return a.api, a.ops
	case err := <-done:
		t.Fatalf("startup stopped: %v", err)
	case <-time.After(10 * time.Second):
		t.Fatal("listeners unavailable")
	}
	return nil, nil
}

func audioDatabase(t *testing.T) string {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	defer pool.Close()
	if err := sessionstore.New(pool, h.Store).Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := sessionprivacy.New(pool).Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	return h.URL
}

func TestCombinedHTTP(t *testing.T) {
	bench := docstoretest.Open(t)
	redis := redistest.Config(t, os.Getenv)
	host, port, err := net.SplitHostPort(redis.Addr)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("REDIS_DB_HOST", host)
	t.Setenv("REDIS_DB_PORT", port)
	t.Setenv("REDIS_DB_PASSWORD", redis.Password)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1])
	admin := redistest.Unique(t, "local-")
	uid := redistest.Unique(t, "viewer-")
	if _, err = bench.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{"name": "Local viewer"}); err != nil {
		t.Fatal(err)
	}
	t.Setenv("ADMIN_KEY", admin)
	t.Setenv("ADMIN_KEY_AUTH_ENABLED", "true")
	t.Setenv("ENCRYPTION_SECRET", strings.Repeat("x", 32))
	t.Setenv("GO_BATCH_SESSION_UID_ALLOWLIST", "fixture-protected")
	keys, token := firebaseFixture(t, os.Getenv("FIRESTORE_PROJECT"), uid)
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)
	t.Setenv("REVIEW_SURFACE_MODE", "off")
	t.Setenv("SPACES_SYNC_API_ENABLED", "false")
	for _, mode := range []string{"read-only", "all"} {
		t.Run(mode, func(t *testing.T) {
			// Read-only serving opens the session database only for synchttp-receipts-wait.
			t.Setenv("APID_DATABASE_URL", audioDatabase(t))
			// Each boot reads the flag store afresh: admit the viewer in one mode only.
			admitted := mode == "read-only"
			receiptWaitRule(t, bench, uid, admitted)
			var names []string
			for _, d := range registeredUnits() {
				if mode == "all" || d.Mode == ModeReadOnly || d.Reads != nil {
					names = append(names, d.Declaration.Name)
				}
			}
			deps := &batch{uploadObjects: &originalObjects{staged: make(map[session.IdempotencyKey][]byte)}}
			api, ops := startSelected(t, deps, mode, "--allowlist="+strings.Join(names, ","))
			client := &http.Client{Timeout: 5 * time.Second}
			defer client.CloseIdleConnections()
			awaitReady(t, client, "http://"+ops.String()+"/readyz")
			base := "http://" + api.String()
			apidRequest(t, client, "GET", base+"/v1/candidates/control", "", 401)
			for _, tc := range []struct {
				path   string
				status int
				want   string
			}{
				{"/v1/users/me/llm-usage/total", 200, `"total_cost_usd":0.0`},
				{"/v1/entities?type=project", 404, `"detail":"review_surface_disabled"`},
				{"/v1/review/changes", 404, `"detail":"review_surface_disabled"`},
				{"/v1/review/open-loops", 404, `"detail":"review_surface_disabled"`},
				{"/v1/spaces/demo/changes", 503, `"code":"spaces_sync_api_disabled"`},
			} {
				got := apidRequest(t, client, "GET", base+tc.path, token, tc.status)
				if !bytes.Contains(got, []byte(tc.want)) {
					t.Errorf("%s: got %s", tc.path, got)
				}
			}
			want, readStatus := 401, 200
			if mode == "read-only" {
				want, readStatus = 404, 404
			}
			apidRequest(t, client, "GET", base+"/v1/calendar/onboarding/status", admin+uid, readStatus)
			if mode == "all" {
				checkActionItemAdmission(t, client, base)
				metrics := apidRequest(t, client, "GET", "http://"+ops.String()+"/metrics", "", 200)
				if !bytes.Contains(metrics, []byte("omi_apid_emulator_activity_total 1\n")) {
					t.Fatal("expected one activity admission")
				}
			}
			if mode == "all" {
				if got := apidRequest(t, client, "GET", base+"/v1/action-items/search?query=fixture", token, 200); strings.TrimSpace(string(got)) != `{"action_items":[]}` {
					t.Fatalf("offline search: %s", got)
				}
				if got := apidRequest(t, client, "GET", base+"/v1/messaging/links", token, 200); bytes.Count(got, []byte("channel_disabled")) != 3 || !bytes.Contains(got, []byte(`"links":[]`)) {
					t.Fatalf("disabled channels: %s", got)
				}
			}
			if got := apidRequest(t, client, "GET", base+"/v2/desktop/releases/example", "", 422); !bytes.Contains(got, []byte(`"loc":["header","secret-key"]`)) {
				t.Fatalf("required release header: %s", got)
			}
			apidRequest(t, client, "POST", base+"/v1/candidates/example/reject", "", want)
			sub := apidRequest(t, client, "GET", base+"/v1/users/me/subscription", token, readStatus)
			if mode == "all" && !bytes.Contains(sub, []byte(`"transcription_seconds_limit":18000`)) {
				t.Fatalf("subscription: %s", sub)
			}
			apidRequest(t, client, "POST", base+"/v1/users/processing-backlog/process", "", want)
			checkReceiptWait(t, client, base, token, uid, admitted)
			if admitted {
				checkSessionReceipt(t, client, base, token, uid)
				checkFullWindow(t, base, token)
			}
		})
	}
}

func checkActionItemAdmission(t *testing.T, client *http.Client, base string) {
	t.Helper()
	for body, want := range map[string]int{"{": 422, "{}": 401} {
		req, err := http.NewRequestWithContext(t.Context(), http.MethodPost, base+"/v1/action-items", strings.NewReader(body))
		if err != nil {
			t.Fatal(err)
		}
		req.Header.Set("Content-Type", "application/json")
		resp, err := client.Do(req)
		if err != nil {
			t.Fatal(err)
		}
		if err := resp.Body.Close(); err != nil {
			t.Fatal(err)
		}
		if resp.StatusCode != want {
			t.Errorf("unauthenticated create with %q: got %d, want %d", body, resp.StatusCode, want)
		}
	}
}

func TestOpenQueueWrapsDatabaseError(t *testing.T) {
	t.Setenv("APID_DATABASE_URL", "postgres://127.0.0.1:invalid/db")
	err := new(batch).openQueue(t.Context(), false)
	if errors.Unwrap(err) == nil || !strings.Contains(err.Error(), "cannot open API queue: parse database url") {
		t.Fatalf("missing queue cause: %v", err)
	}
}

func TestFirestoreOnlyReadinessWithoutRedis(t *testing.T) {
	bench := docstoretest.Open(t)
	t.Setenv("FIRESTORE_PROJECT", strings.Split(bench.Raw.Doc("test/doc").Path, "/")[1])
	t.Setenv("ENCRYPTION_SECRET", strings.Repeat("x", 32))
	for _, port := range []string{"", "1"} {
		t.Run("port="+port, func(t *testing.T) {
			t.Setenv("REDIS_DB_HOST", "127.0.0.1")
			t.Setenv("REDIS_DB_PORT", port)
			b := &batch{}
			_, ops := startSelected(t, b, "read-only", "--allowlist=memories,review,entitlements")
			// Establish the emulator connection outside the probe's two-second budget.
			if _, err := b.docs.ReadDeletionMarker(t.Context(), "apid-readiness-probe"); err != nil {
				t.Fatal(err)
			}
			client := &http.Client{Timeout: 5 * time.Second}
			defer client.CloseIdleConnections()
			apidRequest(t, client, "GET", "http://"+ops.String()+"/readyz", "", 200)
			if (b.redis != nil) != (port != "") {
				t.Error("unexpected optional rate limiter configuration")
			}
			// The gate's cache has no Redis (port "") or a dead one (port 1): Firestore answers.
			if marker, err := b.Status(t.Context(), "apid-gate-probe"); err != nil || marker.Exists {
				t.Fatalf("gate without a usable Redis: %+v, %v", marker, err)
			}
		})
	}
}

type unreadableMarkers struct{}

func (unreadableMarkers) ReadDeletionMarker(context.Context, string) (map[string]any, error) {
	return nil, errors.New("firestore unavailable")
}

// With Redis and Firestore both down the gate returns an error, which the shell answers with
// Python's retryable 503 (apix TestGateUnreadableMarkerIs503AndTheHandlerDoesNotRun).
func TestGateFailsClosedWhenRedisAndFirestoreFail(t *testing.T) {
	down, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 50 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	markers, err := deletionmarkercache.New(unreadableMarkers{}, down, "based-hardware", "omi-uc1", deletionmarkercache.MaxTTL, clock.System{}, prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	if _, err := (&batch{markers: markers}).Status(t.Context(), "u1"); err == nil {
		t.Fatal("an unreadable marker was read as absent")
	}
}
func TestFixtureRequiresDemoEmulator(t *testing.T) {
	keys, _ := firebaseFixture(t, "demo-proof", "owner")
	t.Setenv("APID_FIREBASE_JWKS_FILE", keys)
	for name, tc := range map[string]struct{ project, host string }{
		"no emulator": {"demo-proof", ""}, "non-demo project": {"ordinary", "127.0.0.1:18089"}, "remote emulator": {"demo-proof", "192.0.2.1:18089"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Setenv("FIRESTORE_PROJECT", tc.project)
			t.Setenv("FIRESTORE_EMULATOR_HOST", tc.host)
			_, err := new(batch).server(t.Context(), options{}, nil)
			if err == nil || !strings.Contains(err.Error(), "APID_FIREBASE_JWKS_FILE") {
				t.Fatalf("fixture startup error = %v", err)
			}
		})
	}
}

func TestRedisTLSFollowsPythonEnv(t *testing.T) {
	t.Setenv("REDIS_DB_HOST", "127.0.0.1")
	t.Setenv("REDIS_DB_PORT", "6379")
	selected := registry{{needsRedis: true}}
	plain := &batch{}
	if err := plain.openSelected(t.Context(), options{}, selected, apix.Authenticators{}); err != nil || plain.redis == nil {
		t.Fatalf("plain redis: %v", err)
	}
	if err := plain.redis.Close(); err != nil {
		t.Fatal(err)
	}
	// TLS on reaches redisx.New, which refuses a CA file it cannot read.
	t.Setenv("REDIS_DB_TLS", "true")
	t.Setenv("REDIS_DB_TLS_CA_CERT", t.TempDir()+"/missing.pem")
	if err := new(batch).openSelected(t.Context(), options{}, selected, apix.Authenticators{}); err == nil || !strings.Contains(err.Error(), "TLS CA") {
		t.Fatalf("TLS with a missing CA file: %v", err)
	}
	t.Setenv("REDIS_DB_TLS", "treu")
	if err := new(batch).openSelected(t.Context(), options{}, selected, apix.Authenticators{}); err == nil || !strings.Contains(err.Error(), "REDIS_DB_TLS") {
		t.Fatalf("unknown REDIS_DB_TLS: %v", err)
	}
}
