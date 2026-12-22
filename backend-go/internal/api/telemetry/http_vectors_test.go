package telemetry

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

type httpVector struct {
	Name     string            `json:"name"`
	Method   string            `json:"method"`
	Path     string            `json:"path"`
	Query    map[string]string `json:"query"`
	Headers  map[string]string `json:"headers"`
	Body     json.RawMessage   `json:"body"`
	Raw      *string           `json:"raw"`
	Status   int               `json:"status"`
	Response json.RawMessage   `json:"response"`
	Text     *string           `json:"text"`
}

type httpVectors struct {
	UID        string       `json:"uid"`
	SigningKey string       `json:"signing_key"`
	ValidToken string       `json:"valid_token"`
	Cases      []httpVector `json:"cases"`
}

func loadHTTPVectors(t *testing.T) httpVectors {
	t.Helper()
	raw, err := os.ReadFile("testdata/http.json")
	if err != nil {
		t.Fatalf("read vectors: %v", err)
	}
	var out httpVectors
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatalf("decode vectors: %v", err)
	}
	return out
}

// shellOwned names the recorded cases whose answer is the shell's, not this unit's: the
// admin key is checked by the shell before the unit sees the request, so a missing or
// wrong key never reaches a decoder here (docs/ports/telemetry/requests/apix-shapes.md).
func shellOwned() []string {
	return []string{
		"aggregates without a key", "aggregates with a wrong key", "aggregates malformed and unauthenticated",
		"seal without a key", "purge without a key", "enroll without a key", "admin list without the key header",
		"admin list with a wrong key", "admin get with a wrong key", "admin create with a wrong key",
		"admin create malformed and unauthenticated", "admin update with a wrong key", "admin delete with a wrong key",
	}
}

type issue struct {
	Type string `json:"type"`
	Loc  []any  `json:"loc"`
}

// issuesOf reads a FastAPI validation list as (type, loc) pairs, which is what clients and
// the oracle compare. The decode offset of a body that is not JSON is the decoder's own.
func issuesOf(t *testing.T, body any) ([]issue, bool) {
	t.Helper()
	var envelope struct {
		Detail json.RawMessage `json:"detail"`
	}
	if err := json.Unmarshal([]byte(plainJSON(t, body)), &envelope); err != nil || len(envelope.Detail) == 0 || envelope.Detail[0] != '[' {
		return nil, false
	}
	var out []issue
	if err := json.Unmarshal(envelope.Detail, &out); err != nil {
		t.Fatalf("decode issues: %v", err)
	}
	for index := range out {
		if out[index].Type == "json_invalid" {
			out[index].Loc = out[index].Loc[:1]
		}
	}
	return out, true
}

func vectorRequest(v httpVector) request {
	req := request{method: v.Method, path: v.Path, query: map[string][]string{}, headers: v.Headers}
	for name, value := range v.Query {
		req.query[name] = []string{value}
	}
	switch {
	case v.Raw != nil:
		req.body = []byte(*v.Raw)
	case len(v.Body) > 0 && string(v.Body) != "null":
		req.body = v.Body
	}
	return req
}

// TestHandlersAnswerAsTheFastAPIRoutersDo replays testdata/http.json, which
// rules/gen/gen_http_vectors.py recorded from the six serving routers: every request that
// Python answers before touching a store must get the same status and the same body here.
func TestHandlersAnswerAsTheFastAPIRoutersDo(t *testing.T) {
	t.Parallel()
	vectors := loadHTTPVectors(t)
	replayed := 0
	for _, v := range vectors.Cases {
		if slices.Contains(shellOwned(), v.Name) {
			continue
		}
		replayed++
		t.Run(v.Name, func(t *testing.T) {
			t.Parallel()
			ports := &recorder{}
			got := serve(t, newUnit(t, ports), vectorRequest(v))
			if got.status != v.Status {
				t.Fatalf("status: got %d, want %d (body %s)", got.status, v.Status, plainJSON(t, got.body))
			}
			if v.Text != nil {
				if text := as[string](got.body); text != *v.Text {
					t.Fatalf("page:\n got %q\nwant %q", got.body, *v.Text)
				}
				return
			}
			var want any
			if err := json.Unmarshal(v.Response, &want); err != nil {
				t.Fatalf("decode expected response: %v", err)
			}
			if wantIssues, isList := issuesOf(t, want); isList {
				gotIssues, _ := issuesOf(t, got.body)
				if plainJSON(t, gotIssues) != plainJSON(t, wantIssues) {
					t.Fatalf("issues:\n got %s\nwant %s", plainJSON(t, gotIssues), plainJSON(t, wantIssues))
				}
				return
			}
			if plainJSON(t, got.body) != plainJSON(t, want) {
				t.Fatalf("body:\n got %s\nwant %s", plainJSON(t, got.body), plainJSON(t, want))
			}
			for _, name := range ports.reached {
				if name != "FleetLimiter.Reserve" {
					t.Fatalf("reached %s for a request Python answers without a store", name)
				}
			}
		})
	}
	if replayed < 75 {
		t.Fatalf("replayed %d cases, want at least 75", replayed)
	}
}

// TestUnsubscribeTokenIsThePythonToken checks the mint against the token Python minted for
// the same key and uid, and that the writer route opts out exactly the token's owner.
func TestUnsubscribeTokenIsThePythonToken(t *testing.T) {
	t.Parallel()
	vectors := loadHTTPVectors(t)
	if got := MintUnsubscribeToken([]byte(vectors.SigningKey), vectors.UID); got != vectors.ValidToken {
		t.Fatalf("token: got %q, want %q", got, vectors.ValidToken)
	}
	ports := &recorder{}
	got := serve(t, newUnit(t, ports), request{
		method: "POST", path: "/email/unsubscribe", query: map[string][]string{"token": {vectors.ValidToken}},
	})
	if got.status != 200 || len(ports.optOuts) != 1 || ports.optOuts[0] != vectors.UID {
		t.Fatalf("status %d, opt-outs %v: want 200 and exactly [%s]", got.status, ports.optOuts, vectors.UID)
	}
}

// TestUnsubscribeRefusesEveryTokenThatIsNotTheMintedOne is the signed-token rule: a token
// is accepted only when it is byte for byte the one minted for its uid with the key. A
// tampered signature, another uid on this signature, added padding, a different key and an
// empty key are all refused, and a refused token writes nothing.
func TestUnsubscribeRefusesEveryTokenThatIsNotTheMintedOne(t *testing.T) {
	t.Parallel()
	key := []byte(testKey)
	good := MintUnsubscribeToken(key, testUID)
	other := MintUnsubscribeToken(key, "uid-test-other")
	if uid, ok := verifyUnsubscribeToken(key, good); !ok || uid != testUID {
		t.Fatalf("minted token: got %q, %v", uid, ok)
	}
	cut := func(token string, part int) string {
		for index, r := range token {
			if r == '.' {
				if part == 0 {
					return token[:index]
				}
				return token[index+1:]
			}
		}
		return token
	}
	refused := map[string]string{
		"empty":                 "",
		"no dot":                "abc",
		"tampered signature":    good[:len(good)-1] + "A",
		"another uid":           cut(other, 0) + "." + cut(good, 1),
		"padding added":         good + "=",
		"signature of another":  cut(good, 0) + "." + cut(other, 1),
		"undecodable uid":       "!!!." + cut(good, 1),
		"empty uid":             "." + cut(good, 1),
		"minted with other key": MintUnsubscribeToken([]byte("another-key"), testUID),
	}
	for name, token := range refused {
		if _, ok := verifyUnsubscribeToken(key, token); ok {
			t.Errorf("%s: token was accepted", name)
		}
		ports := &recorder{}
		got := serve(t, newUnit(t, ports), request{
			method: "POST", path: "/email/unsubscribe", query: map[string][]string{"token": {token}},
		})
		if got.status != 400 || got.body != unsubscribeErrorPage || len(ports.optOuts) != 0 {
			t.Errorf("%s: status %d, opt-outs %v: want the neutral 400 and no write", name, got.status, ports.optOuts)
		}
	}
	if _, ok := verifyUnsubscribeToken(nil, good); ok {
		t.Error("an empty key accepted a token")
	}
}

func TestUnsubscribeServesVerbatimHTML(t *testing.T) {
	t.Parallel()
	vectors := loadHTTPVectors(t)
	for _, v := range vectors.Cases {
		if v.Path != "/email/unsubscribe" || v.Text == nil {
			continue
		}
		t.Run(v.Name, func(t *testing.T) {
			t.Parallel()
			kit, err := apitest.Mount(newUnit(t, &recorder{}), apitest.Deps{
				Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Clock: fixedClock(),
			})
			if err != nil {
				t.Fatal(err)
			}
			req := httptest.NewRequestWithContext(t.Context(), v.Method, v.Path, http.NoBody)
			query := req.URL.Query()
			for name, value := range v.Query {
				query.Set(name, value)
			}
			req.URL.RawQuery = query.Encode()
			got := httptest.NewRecorder()
			kit.Handler().ServeHTTP(got, req)
			if got.Code != v.Status || got.Body.String() != *v.Text {
				t.Fatalf("status and body: got %d %q, want %d %q", got.Code, got.Body.String(), v.Status, *v.Text)
			}
			if got.Header().Get("Content-Type") != htmlContentType ||
				got.Header().Get("Content-Length") != strconv.Itoa(len(*v.Text)) {
				t.Fatalf("wrong HTML response headers: %v", got.Header())
			}
		})
	}
}

func TestFeedbackActivityFollowsJSONParsing(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, body   string
		wantActivity bool
	}{
		{name: "invalid fields", body: "{}", wantActivity: true},
		{name: "invalid syntax", body: "x"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			ports := (&recorder{}).ports()
			var recordedOwner string
			ports.FeedbackActivity = func(_ context.Context, call apix.Call, _, _, _ string) {
				recordedOwner = call.Tenant()
			}
			unit, err := Unit(ports, Config{}, fixedClock())
			if err != nil {
				t.Fatal(err)
			}
			handler := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
			req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v1/mobile/feedback", strings.NewReader(tc.body))
			req.Header.Set("Authorization", apitest.Bearer(testUID))
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set("X-App-Platform", "ios")
			got := httptest.NewRecorder()
			handler.ServeHTTP(got, req)
			wantOwner := ""
			if tc.wantActivity {
				wantOwner = testUID
			}
			if got.Code != http.StatusUnprocessableEntity || recordedOwner != wantOwner {
				t.Errorf("status %d, activity owner %q; want 422, activity owner %q", got.Code, recordedOwner, wantOwner)
			}
		})
	}
}

func TestAuthenticatedActivityDependsOnBodyParsing(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		method, path, body string
		want               bool
	}{
		{"POST", "/v1/telemetry/client/batches", "x", true},
		{"POST", "/v1/telemetry/home-rows", "x", true},
		{"POST", "/v1/telemetry/fleet", "{}", false},
		{"GET", "/v1/csat/config", "", true},
		{"POST", "/v1/csat/ratings", "{}", true},
		{"POST", "/v1/csat/ratings", "x", false},
		{"GET", "/v1/announcements/pending", "", true},
		{"POST", "/v1/announcements/a/dismiss", "{}", true},
		{"POST", "/v1/announcements/a/dismiss", "x", false},
		{"GET", "/v1/announcements/general", "", false},
	} {
		t.Run(tc.path+tc.body, func(t *testing.T) {
			t.Parallel()
			ports := (&recorder{}).ports()
			calls := 0
			ports.FeedbackActivity = func(_ context.Context, call apix.Call, platform, hash, version string) {
				calls++
				if call.Tenant() != testUID || platform != "ios" || hash != "abcd1234" || version != "1.0" {
					t.Error("missing owner or device headers")
				}
			}
			unit, err := Unit(ports, Config{}, fixedClock())
			if err != nil {
				t.Fatal(err)
			}
			handler := apitest.Open(t, unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}).Handler()
			req := httptest.NewRequestWithContext(t.Context(), tc.method, tc.path, strings.NewReader(tc.body))
			req.Header.Set("Authorization", apitest.Bearer(testUID))
			req.Header.Set("Content-Type", "application/json")
			req.Header.Set("X-App-Platform", "ios")
			req.Header.Set("X-Device-Id-Hash", "abcd1234")
			req.Header.Set("X-App-Version", "1.0")
			got := httptest.NewRecorder()
			handler.ServeHTTP(got, req)
			if (calls == 1) != tc.want || calls > 1 {
				t.Errorf("status %d, activity calls %d, want activity %v", got.Code, calls, tc.want)
			}
		})
	}
}
