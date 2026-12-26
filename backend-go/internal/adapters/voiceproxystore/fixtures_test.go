package voiceproxystore_test

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	fixturePath = "../../api/voiceproxy/testdata/"
	testUID     = "uid-test-voice-proxy"
	modelPath   = "/v1/auto/model-pick"
	vendorPath  = "/api/v2/data/llms/models"
	fixtureKey  = "fixture-only-aa-key-0123456789"
)

type fixture struct {
	Schema string   `json:"schema"`
	Unit   string   `json:"unit"`
	ID     string   `json:"id"`
	Rules  []string `json:"rules"`
	Given  struct {
		Clock     time.Time `json:"clock"`
		Firestore map[string]struct {
			Fields map[string]map[string]json.RawMessage `json:"fields"`
		} `json:"firestore"`
		Providers []providerRow `json:"providers"`
	} `json:"given"`
	When struct {
		Method  string          `json:"method"`
		Path    string          `json:"path"`
		Query   [][2]string     `json:"query"`
		Headers [][2]string     `json:"headers"`
		JSON    json.RawMessage `json:"json"`
	} `json:"when"`
	Then json.RawMessage `json:"then"`
}

type providerRow struct {
	Lane  string `json:"lane"`
	Match struct {
		Method string `json:"method"`
		Path   string `json:"path"`
	} `json:"match"`
	Respond struct {
		Status int             `json:"status"`
		JSON   json.RawMessage `json:"json"`
	} `json:"respond"`
}

type expectedWire struct {
	Status      int               `json:"status"`
	Body        string            `json:"body"`
	Headers     map[string]string `json:"headers"`
	UserAfter   map[string]string `json:"user_after"`
	ModelKey    bool              `json:"model_key"`
	VendorCalls int64             `json:"vendor_calls"`
}

func readJSON[T any](t *testing.T, path string) T {
	t.Helper()
	contents, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return decodeJSON[T](t, contents)
}

func decodeJSON[T any](t *testing.T, data []byte) T {
	t.Helper()
	var value T
	if err := json.Unmarshal(data, &value); err != nil {
		t.Fatal(err)
	}
	return value
}

// The inputs remain recorder-ready drafts with then:null. The separate wire
// expectations come from Python's catalogue, validation, scoring and XML helpers.
func TestSliceOneDraftCases(t *testing.T) {
	redis := redistest.Open(t, os.Getenv)
	if reply, err := redis.Do(t.Context(), "PING"); err != nil || reply.Str != "PONG" {
		t.Fatalf("Redis PING = %+v, %v", reply, err)
	}
	limiter := noSliceOneLimits{redis, redistest.Unique(t, "voiceproxy-test-limiter:")}
	t.Cleanup(func() {
		if _, err := redis.Del(context.Background(), limiter.key); err != nil {
			t.Error(err)
		}
	})
	wire := readJSON[map[string]expectedWire](t, fixturePath+"slice-1-wire.json")
	files, err := filepath.Glob(fixturePath + "slice-1/*.json")
	if err != nil || len(files) < 30 || len(files) != len(wire) {
		t.Fatalf("draft cases=%d wire=%d err=%v", len(files), len(wire), err)
	}
	for _, file := range files {
		test := readJSON[fixture](t, file)
		expected, ok := wire[test.ID]
		if !ok || test.ID+".json" != filepath.Base(file) || test.Schema != "parity-case/v1" ||
			test.Unit != voiceproxy.Name || string(test.Then) != "null" ||
			len(test.Rules) != 1 || test.Rules[0] != caseRule(test) {
			t.Fatalf("%s is not a valid draft case", file)
		}
		t.Run(test.ID, func(t *testing.T) {
			runDraft(t, test, expected, limiter)
		})
	}
	if _, exists, err := redis.Get(t.Context(), limiter.key); err != nil || exists {
		t.Errorf("Slice 1 changed a Redis limiter key: exists=%t, err=%v", exists, err)
	}
}

func caseRule(test fixture) string {
	switch test.When.Path {
	case "/v1/tts/voices":
		return "vp-voices"
	case "/v1/users/voice":
		if test.When.Method == http.MethodPatch {
			return "vp-voice-set"
		}
		return "vp-voice-get"
	case modelPath:
		return "vp-modelpick"
	case "/appcast.xml":
		return "vp-appcast"
	case "/updates/latest":
		return "vp-latest"
	case "/download":
		return "vp-download"
	default:
		return ""
	}
}

func runDraft(t *testing.T, test fixture, expected expectedWire, limiter apix.Limiter) {
	t.Helper()
	bench := docstoretest.Open(t)
	for path, doc := range test.Given.Firestore {
		fields := make(map[string]any, len(doc.Fields))
		for name, value := range doc.Fields {
			fields[name] = fieldValue(t, value)
		}
		seed(t, bench, path, fields)
	}
	c := clock.Fixed{T: test.Given.Clock}
	var calls atomic.Int64
	var upstream *voiceproxystore.ArtificialAnalysis
	if expected.ModelKey {
		upstream = vendorStub(t, c, func(w http.ResponseWriter, r *http.Request) {
			calls.Add(1)
			for _, row := range test.Given.Providers {
				if row.Lane == "artificialanalysis" && r.URL.Path == row.Match.Path && r.Method == row.Match.Method {
					w.WriteHeader(row.Respond.Status)
					if _, err := w.Write(row.Respond.JSON); err != nil {
						t.Error(err)
					}
					return
				}
			}
			w.WriteHeader(599)
		})
	}
	pick, err := voiceproxystore.NewModelPick(c, upstream)
	if err != nil {
		t.Fatal(err)
	}
	ports := makePorts(t, bench.Store, bench.Store, c, pick, func() {})
	kit := mount(t, ports, emulatorGate{bench.Store}, limiter, c)
	query := make(url.Values)
	for _, pair := range test.When.Query {
		query.Add(pair[0], pair[1])
	}
	target := test.When.Path
	if len(query) != 0 {
		target += "?" + query.Encode()
	}
	req := httptest.NewRequestWithContext(t.Context(), test.When.Method, target, bytes.NewReader(test.When.JSON))
	req.Header.Set("Content-Type", "application/json")
	for _, pair := range test.When.Headers {
		req.Header.Add(pair[0], pair[1])
	}
	res := httptest.NewRecorder()
	kit.Handler().ServeHTTP(res, req)
	checkWire(t, res, expected)
	if count := calls.Load(); count != expected.VendorCalls {
		t.Errorf("vendor calls = %d, want %d", count, expected.VendorCalls)
	}
	if strings.Contains(string(kit.Logs())+res.Body.String(), fixtureKey) {
		t.Error("model key leaked to a response or log")
	}
	if expected.UserAfter != nil {
		assertUser(t, bench, testUID, expected.UserAfter)
	}
}

type noSliceOneLimits struct {
	redis *redisx.Client
	key   string
}

func (l noSliceOneLimits) Take(ctx context.Context, _ apix.RateLimit, _ string) (apix.Count, error) {
	_, err := l.redis.Incr(ctx, l.key)
	return apix.Count{}, err
}

func fieldValue(t *testing.T, field map[string]json.RawMessage) any {
	t.Helper()
	for key, value := range field {
		switch key {
		case "stringValue":
			return decodeJSON[string](t, value)
		case "integerValue":
			n, err := strconv.ParseInt(decodeJSON[string](t, value), 10, 64)
			if err != nil {
				t.Fatal(err)
			}
			return n
		case "booleanValue":
			return decodeJSON[bool](t, value)
		case "nullValue":
			return nil
		case "arrayValue":
			array := decodeJSON[struct {
				Values []map[string]json.RawMessage `json:"values"`
			}](t, value)
			values := make([]any, 0, len(array.Values))
			for _, item := range array.Values {
				values = append(values, fieldValue(t, item))
			}
			return values
		default:
			t.Fatalf("unsupported test field %s", key)
		}
	}
	t.Fatal("empty fixture field")
	return nil
}

func checkWire(t *testing.T, res *httptest.ResponseRecorder, expected expectedWire) {
	t.Helper()
	if res.Code != expected.Status || res.Body.String() != expected.Body {
		t.Errorf("response = %d %q, want %d %q", res.Code, res.Body.String(), expected.Status, expected.Body)
	}
	for key, value := range expected.Headers {
		if got := res.Header().Get(key); got != value {
			t.Errorf("%s = %q, want %q", key, got, value)
		}
	}
}

func makePorts(t *testing.T, data, customer *docstore.Store, c clock.Clock, models voiceproxy.ModelPick, rejected func()) voiceproxy.Ports {
	t.Helper()
	voices, err := voiceproxystore.NewVoicePrefs(data)
	if err != nil {
		t.Fatal(err)
	}
	releases, err := voiceproxystore.NewReleases(customer, c, rejected)
	if err != nil {
		t.Fatal(err)
	}
	return voiceproxy.Ports{Voices: voices, Releases: releases, Models: models, ApprovalA: models != nil}
}

type emulatorGate struct{ docs *docstore.Store }

func (g emulatorGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	fields, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}

func mount(t *testing.T, ports voiceproxy.Ports, gate apix.Gate, limiter apix.Limiter, c clock.Clock) *apitest.Kit {
	t.Helper()
	unit, err := voiceproxy.Unit(ports)
	if err != nil {
		t.Fatal(err)
	}
	return apitest.Open(t, unit, apitest.Deps{Gate: gate, Limiter: limiter, Clock: c})
}

func seed(t *testing.T, b docstoretest.Bench, path string, fields map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func assertUser(t *testing.T, b docstoretest.Bench, uid string, expected map[string]string) {
	t.Helper()
	snap, err := b.Raw.Doc("users/" + uid).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	actual := snap.Data()
	if len(actual) != len(expected) {
		t.Errorf("user fields = %v, want %v", actual, expected)
	}
	for key, value := range expected {
		if actual[key] != value {
			t.Errorf("user %s = %v, want %v", key, actual[key], value)
		}
	}
}

func vendorStub(t *testing.T, c clock.Clock, serve http.HandlerFunc) *voiceproxystore.ArtificialAnalysis {
	t.Helper()
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.RequestURI() != vendorPath || r.Header.Get("X-Api-Key") != fixtureKey {
			t.Error("unexpected vendor request")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		serve(w, r)
	}))
	t.Cleanup(upstream.Close)
	client, err := httpx.New(upstream.URL, 0, voiceproxystore.ArtificialAnalysisTimeout, c)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	source, err := voiceproxystore.NewArtificialAnalysis(true, fixtureKey, client)
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(fmt.Sprintf("%v %+v %#v", source, source, source), fixtureKey) {
		t.Error("model source formats its key")
	}
	return source
}
