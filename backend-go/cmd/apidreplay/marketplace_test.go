package apidreplay

import (
	"bytes"
	"compress/zlib"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/privacywindow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdfcm"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// Catalog cache names are shared across users. Use one connection in a separate
// test database so the appsstore package can run its own cache tests concurrently.
func catalogRedis(t *testing.T) *redisx.Client {
	t.Helper()
	cfg := redistest.Config(t, os.Getenv)
	cfg.MaxActive = 1
	cfg.MaxIdle = 1
	r, err := redisx.New(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := r.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	if _, err = r.Do(t.Context(), "SELECT", "13"); err != nil {
		t.Fatal(err)
	}
	if len(scanKeys(t.Context(), t, r)) != 0 {
		t.Fatal("catalog test database already in use")
	}
	return r
}

func TestMarketplace(t *testing.T)         { runMarket(t, "marketplace") }
func TestIntegrationURL(t *testing.T)      { runMarket(t, "integration-url") }
func TestAppRemoval(t *testing.T)          { runMarket(t, "app-removal") }
func TestAppSummary(t *testing.T)          { runMarket(t, "app-summary") }
func TestIntegrationCallback(t *testing.T) { runMarket(t, "integration-callback") }
func TestAppPending(t *testing.T)          { runMarket(t, "app-pending") }
func TestAppToken(t *testing.T)            { runMarket(t, "app-token") }
func TestAppTasks(t *testing.T)            { runMarket(t, "app-tasks") }
func TestAppReviews(t *testing.T)          { runMarket(t, "app-reviews") }
func TestAppNotification(t *testing.T)     { runMarket(t, "app-notification") }
func TestAppReauthorize(t *testing.T)      { runMarket(t, "app-reauthorize") }
func TestAppInstalls(t *testing.T)         { runMarket(t, "app-installs") }
func TestAppKeys(t *testing.T)             { runMarket(t, "app-keys") }
func TestAppOAuth(t *testing.T)            { runMarket(t, "app-oauth") }
func runMarket(t *testing.T, unit string) {
	t.Helper()
	if os.Getenv(docstoretest.HostEnv) == "" && os.Getenv(docstoretest.RequiredEnv) != "1" {
		t.Skip("no emulator")
	}
	files, err := filepath.Glob("../../parity/port_goldens/" + unit + "/" + unit + "-*.json")
	if err != nil || len(files) == 0 {
		t.Fatalf("marketplace cases: %v", err)
	}
	r := catalogRedis(t)
	records := pythonRecords(t)
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var c parityCase
		var extra marketExtra
		if err = json.Unmarshal(raw, &extra); err != nil {
			t.Fatal(err)
		}
		decoder := json.NewDecoder(bytes.NewReader(raw))
		decoder.UseNumber()
		if err = decoder.Decode(&c); err != nil || c.Then == nil {
			t.Errorf("%s: %v", file, err)
			continue
		}
		t.Run(c.ID, func(t *testing.T) {
			transport := marketTransport(t, extra)
			if unit == "app-removal" {
				observeInvalidations(t, r, extra.Then.Invalidations)
			}
			for k, v := range c.Given.Redis {
				if _, err := r.Do(t.Context(), "SET", k, v); err != nil {
					t.Fatal(err)
				}
			}
			for k, v := range extra.Given.RedisSets {
				if _, err := r.Do(t.Context(), append([]string{"SADD", k}, v...)...); err != nil {
					t.Fatal(err)
				}
			}
			checkMarket(t, c, r, records, transport, extra)
		})
	}
}

func checkMarket(t *testing.T, c parityCase, r *redisx.Client, records func(string, string) bool, transport http.RoundTripper, extra marketExtra) {
	t.Helper()
	settings := extra.Given.Env
	cacheBefore := catalogCache(t, r)
	host := os.Getenv(docstoretest.HostEnv)
	b := marketBench(t, c.ID, extra.Then.Cost.Reads)
	project := strings.Split(b.Raw.Doc("probe/probe").Path, "/")[1]
	b.Store.OnPrivacyCommits(privacywindow.New(r, clock.System{}, project, "").Invalidate)
	emulator := restEmulator{base: "http://" + host, documents: "projects/" + project + "/databases/(default)/documents"}
	emulator.seed(t, c.Given.Firestore)
	before := emulator.dump(t)
	fixed := clock.Fixed{T: c.Given.Clock}
	store := appsstore.New(b.Store, r, fixed)
	u := appscatalog.Unit(appscatalog.Ports{Catalog: store, Viewer: store, Signals: store, Creators: store})
	if c.When.Path == "/v1/oauth/authorize" {
		u = appscatalog.AuthorizeUnit(store, store, appscatalog.FirebaseWeb{APIKey: "test-public", Domain: "example.test", Project: "demo-consent"})
	}
	if strings.HasPrefix(c.ID, "integration-url-") {
		u = integrations.URLUnit(integrationsstore.States{Docs: b.Store, Redis: r}, fixed, func(p []byte) (int, error) { return len(p), nil }, settings["BASE_API_URL"], settings["GOOGLE_CLIENT_ID"])
	}
	if strings.HasPrefix(c.ID, "app-reauthorize-") {
		u = appscatalog.ReauthorizeUnit(store, appsstore.MetadataClient{Transport: transport}, func(p []byte) (int, error) { return len(p), nil })
	}
	if strings.HasPrefix(c.ID, "app-installs-") {
		u = appscatalog.InstallUnit(store, appscatalog.Config{}, appsstore.SetupTransport(transport), captureInstallEvents(t, extra.Then.Events))
	}
	if strings.HasPrefix(c.ID, "app-keys-") {
		u = appscatalog.KeyUnit(store, fixed, func(p []byte) (int, error) {
			for i := range 16 {
				p[i] = byte(i)
			}
			return len(p), nil
		})
	}
	if c.When.Path == "/v1/personas" || c.When.Path == "/v1/apps/persona-sources" {
		u = appscatalog.PersonaUnit(store)
	}
	deps := apitest.Deps{Gate: markerGate{b.Store}, Limiter: redisLimiter{r}, Clock: fixed, RecordsActivity: records, ActivityHook: activityHook(env{Docs: b.Store, Redis: r, Clock: fixed})}
	if strings.HasPrefix(c.ID, "app-notification-") || strings.HasPrefix(c.ID, "app-tasks-") {
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthDevAPIKey] = appsstore.AppAuth{Store: store}
		u = appscatalog.NotificationUnit(store, marketDelivery(t, b.Store, transport, fixed), fixed, func() string {
			sum := sha256.Sum256([]byte("parity-id:7:0"))
			sum[6] = sum[6]&0x0f | 0x40
			sum[8] = sum[8]&0x3f | 0x80
			return fmt.Sprintf("%x-%x-%x-%x-%x", sum[:4], sum[4:6], sum[6:8], sum[8:10], sum[10:16])
		})
	}
	if strings.HasPrefix(c.ID, "app-tasks-") {
		items := actionitemstore.New(b.Store, r, nil, fixed, actionitemstore.Config{})
		list := func(ctx context.Context, c apix.Call, q appscatalog.TaskQuery) ([]map[string]any, error) {
			page, err := items.List(ctx, c, actionitemstore.ListQuery{
				Limit: q.Limit, Offset: q.Offset, Completed: q.Completed, ConversationID: q.ConversationID,
				Start: q.Start, End: q.End, DueStart: q.DueStart, DueEnd: q.DueEnd,
			})
			if err != nil {
				return nil, err
			}
			rows := make([]map[string]any, 0, len(page.Rows))
			for _, row := range page.Rows {
				row.Fields["id"] = row.ID
				rows = append(rows, row.Fields)
			}
			return rows, nil
		}

		u = appscatalog.TaskUnit(store, list)
	}
	if strings.HasPrefix(c.ID, "app-reviews-") {
		u = appscatalog.ReviewUnit(store, fixed, marketDelivery(t, b.Store, transport, fixed), func(context.Context, apix.Call) string { return "Test" })
	}
	if strings.HasPrefix(c.ID, "app-removal-") {
		u = appscatalog.RemovalUnit(store)
	}
	pending := strings.HasPrefix(c.ID, "app-pending-")
	if pending || strings.HasPrefix(c.ID, "app-summary-") {
		admin, err := apix.NewAdminKey(apitest.TestAdminKey, true)
		if err != nil {
			t.Fatal(err)
		}
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthAdminKey] = appsstore.AdminAuth{Admin: admin}
		u = appscatalog.SummaryUnit(store)
		if pending {
			u = appscatalog.PendingUnit(store)
		}
	}
	if strings.HasPrefix(c.ID, "integration-callback-") {
		states := integrationsstore.States{Docs: b.Store, Redis: r}
		provider := integrationsstore.Google{States: states, Clock: fixed, Transport: googleLoopback{transport}, Base: settings["BASE_API_URL"], Client: settings["GOOGLE_CLIENT_ID"], Secret: settings["GOOGLE_CLIENT_SECRET"]}
		u = integrations.CallbackUnit(provider, provider.Base != "" && provider.Client != "" && provider.Secret != "")
	}
	if strings.HasPrefix(c.ID, "app-token-") {
		verify := func(_ context.Context, token string) (string, error) {
			switch token {
			case "verified":
				return "uid-test-w1", nil
			case "failure":
				return "", mcpoauth.ReadError(401, "Error verifying Firebase ID token. Please re-authenticate.")
			default:
				return "", fmt.Errorf("invalid test token")
			}
		}
		consent := appsstore.NewConsent(store, verify, transport)
		u = mcpoauth.AppTokenUnit(consent, consent)
	}
	if strings.HasPrefix(c.ID, "app-thumbnails-") {
		u = uploadCase(t, b.Store, &c, extra)
	}
	kit := apitest.Open(t, u, deps)
	rec := httptest.NewRecorder()
	started := clock.System{}.Now()
	kit.Handler().ServeHTTP(rec, request(t, c))
	want := c.Then
	if rec.Code != want.Status {
		t.Errorf("status %d, Python %d", rec.Code, want.Status)
	}
	body := responseBody(rec)
	if strings.Contains(rec.Header().Get("Content-Type"), "json") {
		decoder := json.NewDecoder(bytes.NewReader(rec.Body.Bytes()))
		decoder.UseNumber()
		if err := decoder.Decode(&body); err != nil {
			t.Fatal(err)
		}
	}
	if c.When.Path == "/v1/oauth/authorize" && rec.Code == 200 {
		cookies := rec.Result().Cookies()
		if len(cookies) != 1 || !regexp.MustCompile(`^[A-Za-z0-9_-]{43}$`).MatchString(cookies[0].Value) || strings.Count(rec.Body.String(), cookies[0].Value) != 1 {
			t.Fatal("expected a single consent token in page and cookie")
		}
		token := cookies[0].Value
		rec.Header().Set("Set-Cookie", strings.ReplaceAll(rec.Header().Get("Set-Cookie"), token, "<csrf>"))
		page := strings.NewReplacer(token, "<csrf>", "demo-consent", "<project>").Replace(rec.Body.String())
		body = map[string]any{"$html_sha256": fmt.Sprintf("%x", sha256.Sum256([]byte(page)))}
	}
	if strings.HasPrefix(c.ID, "integration-callback-") {
		body = map[string]any{"$html_sha256": fmt.Sprintf("%x", sha256.Sum256(rec.Body.Bytes()))}
	}
	if pending && rec.Header().Get("X-Omi-App-Review-Versioning") == "1" {
		rows, ok := body.([]any)
		if !ok {
			t.Fatal("expected review submissions")
		}
		for _, row := range rows {
			item, ok := row.(map[string]any)
			if !ok {
				t.Fatal("expected submission")
			}
			snapshot, err := b.Raw.Doc("plugins_data/" + fmt.Sprint(item["id"])).Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			stamp, err := time.Parse(time.RFC3339Nano, fmt.Sprint(item["review_version"]))
			if err != nil || !stamp.Equal(snapshot.UpdateTime) {
				t.Fatalf("submission version %v differs from Firestore", item["review_version"])
			}
			item["review_version"] = "<update_time>"
		}
	}
	for name, val := range want.Headers {
		if got := rec.Header().Get(name); got != val {
			t.Errorf("header %s %q, Python %q", name, got, val)
		}
	}
	if !same(t, body, want.Body) {
		if c.When.Path == "/v1/summary-app-ids" {
			sortSummaryIDs(body)
			sortSummaryIDs(want.Body)
		} else {
			sortCapabilitySets(want.Body)
		}
		if same(t, body, want.Body) {
			t.Log("Python set arrived in a different order")
		} else {
			t.Errorf("body\nGo %s\nPython %s", compact(t, body), compact(t, want.Body))
		}
	}
	checkMarketState(t, c, project, started, before, emulator.dump(t), cacheBefore, catalogCache(t, r))
}

// Redis SMEMBERS does not define a response order.
func sortSummaryIDs(value any) {
	obj, ok := value.(map[string]any)
	if !ok {
		return
	}
	if ids, ok := obj["app_ids"].([]any); ok {
		slices.SortFunc(ids, func(a, b any) int { return strings.Compare(fmt.Sprint(a), fmt.Sprint(b)) })
	}
}

// App.capabilities is Set[str] in Python. Keep the raw recording and sort
// only that field for comparison, never the ordered list of capability groups.
func sortCapabilitySets(v any) {
	switch obj := v.(type) {
	case []any:
		for _, value := range obj {
			sortCapabilitySets(value)
		}
	case map[string]any:
		for key, value := range obj {
			if key == "capabilities" && obj["id"] != nil {
				if names, ok := value.([]any); ok {
					slices.SortFunc(names, func(a, b any) int { return strings.Compare(fmt.Sprint(a), fmt.Sprint(b)) })
				}
			} else {
				sortCapabilitySets(value)
			}
		}
	}
}

// Both runtimes cache JSON strings with different key order and whitespace.
func sameMarketEntry(t *testing.T, got, want any) bool {
	t.Helper()
	for _, item := range []any{got, want} {
		obj := asObject(item)
		if val, ok := obj["value"].(string); ok && json.Valid([]byte(val)) {
			obj["value"] = normal(t, json.RawMessage(val))
		}
	}
	return sameRedisEntry(t, got, want)
}

func catalogCache(t *testing.T, r *redisx.Client) map[string]any {
	t.Helper()
	out := ownerKeys(t.Context(), t, r, "uid-test-w1")
	t.Cleanup(func() { deleteOwnerKeys(t, r, "uid-test-w1") })
	for _, key := range scanKeys(t.Context(), t, r) {
		if _, ok := out[key]; ok {
			continue
		}
		switch key {
		case "conversation_summary_app_ids":
			members, err := r.SMembers(t.Context(), key)
			if err != nil {
				t.Fatal(err)
			}
			slices.Sort(members)
			ttl, err := r.Do(t.Context(), "TTL", key)
			if err != nil {
				t.Fatal(err)
			}
			out[key] = map[string]any{"type": "set", "value": members, "ttl": ttl.Int}
			t.Cleanup(func() {
				if _, delErr := r.Del(context.WithoutCancel(t.Context()), key); delErr != nil {
					t.Error(delErr)
				}
			})
			continue
		case "cache:Z2V0X3B1YmxpY19hcHByb3ZlZF9hcHBzX2RhdGE6djI=", "mcp_oauth_state:" + strings.Repeat("A", 43), "oauth_state:" + strings.Repeat("A", 43), "plugins:alpha:installs", "apps:projection:v2:alpha", "plugins:alpha:reviews", "plugins:beta:reviews", "plugins:gamma:reviews", "plugins:missing:reviews", "plugins:broken:reviews", "cache:public_approved_apps:v3:zlib", "cache:Z2V0X3BvcHVsYXJfYXBwc19kYXRhOnYy", "apps:alpha:money_made", "apps:alpha:usage_count":
		default:
			t.Fatalf("unexpected Redis key %q", key)
		}
		t.Cleanup(func() {
			if _, err := r.Del(context.WithoutCancel(t.Context()), key); err != nil {
				t.Error(err)
			}
		})
		value, found, err := r.Get(t.Context(), key)
		if !found || err != nil {
			t.Fatalf("read %s: %v", key, err)
		}
		ttl, err := r.Do(t.Context(), "TTL", key)
		if err != nil {
			t.Fatal(err)
		}
		entry := map[string]any{"type": "string", "value": value, "ttl": ttl.Int}
		if payload, ok := strings.CutPrefix(value, "omi-zlib-json:1:"); ok {
			reader, err := zlib.NewReader(strings.NewReader(payload))
			if err != nil {
				t.Fatal(err)
			}
			decoded, err := io.ReadAll(reader)
			if closeErr := reader.Close(); closeErr != nil {
				t.Fatal(closeErr)
			}
			if err != nil {
				t.Fatal(err)
			}
			entry["value"] = map[string]any{"$zlib_json": json.RawMessage(decoded)}
		}
		out[key] = entry
	}
	return out
}

type marketExtra struct {
	Given struct {
		IDSeed    byte                `json:"id_seed"`
		Env       map[string]string   `json:"env"`
		RedisSets map[string][]string `json:"redis_sets"`
		Providers []struct {
			Lane    string `json:"lane"`
			Respond struct {
				Status int `json:"status"`
				JSON   any `json:"json"`
			} `json:"respond"`
		} `json:"providers"`
	} `json:"given"`
	Then struct {
		Cost struct {
			Reads int `json:"firestore_reads"`
		} `json:"cost"`
		Thumbnail     any   `json:"thumbnail"`
		Events        []any `json:"events"`
		Invalidations []any `json:"invalidations"`
		Effects       []struct {
			Lane   string `json:"lane"`
			Method string `json:"method"`
			Path   string `json:"path"`
			Digest string `json:"body_sha256"`
		} `json:"effects"`
	} `json:"then"`
}

func marketTransport(t *testing.T, extra marketExtra) http.RoundTripper {
	t.Helper()
	var requests atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		index := int(requests.Add(1)) - 1
		if index >= len(extra.Then.Effects) || index >= len(extra.Given.Providers) {
			t.Errorf("unexpected request %s %s", r.Method, r.URL)
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		call := extra.Then.Effects[index]
		row := extra.Given.Providers[index]
		raw, err := io.ReadAll(r.Body)
		if err != nil {
			t.Error(err)
		}
		var body any
		if json.Unmarshal(raw, &body) == nil {
			raw, err = json.Marshal(body)
			if err != nil {
				t.Error(err)
			}
		}
		if call.Method != r.Method || call.Path != r.URL.Path || call.Lane != row.Lane || call.Digest != fmt.Sprintf("%x", sha256.Sum256(raw)) {
			t.Errorf("provider request %d differs from Python: %s %s", index, r.Method, r.URL)
		}
		if call.Lane == "setup" && r.URL.RawQuery != "keep=a&uid=uid-test-w1" {
			t.Errorf("setup query %s", r.URL.RawQuery)
		}
		if row.Respond.Status != 0 {
			w.WriteHeader(row.Respond.Status)
		}
		if err = json.NewEncoder(w).Encode(row.Respond.JSON); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(func() {
		server.Close()
		if int(requests.Load()) != len(extra.Then.Effects) {
			t.Errorf("requests %d want %d", requests.Load(), len(extra.Then.Effects))
		}
	})
	return &http.Transport{DisableKeepAlives: true, DialContext: func(ctx context.Context, network, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, network, server.Listener.Addr().String())
	}}
}

func marketDelivery(t *testing.T, docs *docstore.Store, tr http.RoundTripper, clk clock.Clock) appsstore.Delivery {
	t.Helper()
	client, err := cloudhttp.New(cloudhttp.Config{HTTP: &http.Client{Transport: tr}, BaseURL: "http://127.0.0.1", Timeout: time.Second * 5})
	if err != nil {
		t.Fatal(err)
	}
	return appsstore.Delivery{Clock: clk, Client: client, Project: "demo-parity", PlainText: pushdfcm.PlainText, Tokens: pushdfcm.FirestoreTokens{Docs: docs}, Token: func(context.Context) (string, error) { return "test-token", nil }}
}
