package edge

import (
	"encoding/json"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const retiredBody = `{"detail":{"error":"feature_retired"}}`

func TestHealthAnswersOKOnGetAndHead(t *testing.T) {
	t.Parallel()
	for _, method := range []string{"GET", "HEAD"} {
		if res := newRig(t).do(method, "/v1/health", request{}); res.status != 200 || res.body != `{"status":"ok"}` {
			t.Errorf("%s /v1/health = %d %s", method, res.status, res.body)
		}
	}
}

func TestEveryRetiredContractAnswers410FeatureRetiredNoStore(t *testing.T) {
	t.Parallel()
	cases := []struct {
		method, pattern string
		req             request
	}{
		{"GET", "/v1/jit/knowledge-ledger/prompt-snapshot", request{}},
		{"GET", "/v1/jit/knowledge-ledger/mirror-snapshot", request{query: map[string][]string{"cursor": {"old"}, "page_size": {"25"}}}},
		{"GET", "/v1/jit/rollout-decision", request{}},
		{"GET", "/v1/jit/trigger-snapshot", request{}},
		{"POST", "/v1/jit/trigger-feedback", request{body: `{"any":"thing"}`}},
		{"POST", "/v1/jit/proactivity/reservations", request{body: `{"any":"thing"}`}},
		{"POST", "/v3/memories/{memory_id}/use", request{path: map[string]string{"memory_id": "old-memory"}, body: `{}`}},
		{"GET", "/v1/frame-requests/temporary/{request_id}/image", request{
			path: map[string]string{"request_id": "old-request"}, query: map[string][]string{"account_generation": {"2"}},
		}},
	}
	for _, c := range cases {
		res := newRig(t).do(c.method, c.pattern, c.req)
		if res.status != 410 || res.body != retiredBody || res.header["Cache-Control"] != "no-store" || res.reason != ReasonFeatureRetired {
			t.Errorf("%s %s = %d %s %v (%s)", c.method, c.pattern, res.status, res.body, res.header, res.reason)
		}
	}
}

func TestRetiredPostRoutesAnswer410WhateverTheBody(t *testing.T) {
	t.Parallel()
	for _, body := range []string{"", "not json", "[1,2", `{"a":1}`} {
		res := newRig(t).do("POST", "/v1/jit/trigger-feedback", request{body: body})
		if res.status != 410 || res.body != retiredBody {
			t.Errorf("body %q = %d %s; the body is never read", body, res.status, res.body)
		}
	}
}

func TestRetiredContractsStillValidateTheirDeclaredQueryParameters(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("GET", "/v1/jit/knowledge-ledger/mirror-snapshot", request{query: map[string][]string{"page_size": {"abc"}}})
	if res.status != 422 || !equal(issues(t, res.body), []string{`int_parsing@["query","page_size"]`}) {
		t.Errorf("page_size=abc = %d %s", res.status, res.body)
	}
	res = newRig(t).do("GET", "/v1/frame-requests/temporary/{request_id}/image", request{query: map[string][]string{"account_generation": {"two"}}})
	if res.status != 422 || !equal(issues(t, res.body), []string{`int_parsing@["query","account_generation"]`}) {
		t.Errorf("account_generation=two = %d %s", res.status, res.body)
	}
}

func TestFeedIsDisabledAndEmptyWithTheServerTime(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("GET", "/v1/proactivity/feed", request{query: map[string][]string{"limit": {"50"}, "cursor": {"abc"}}})
	want := `{"schema_version":1,"enabled":false,"items":[],"next_cursor":"","has_more":false,"server_time":"2026-12-10T22:00:00.123456Z"}`
	if res.status != 200 || res.body != want {
		t.Fatalf("feed = %d %s", res.status, res.body)
	}
}

func TestFeedValidatesLimitAndCursor(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("GET", "/v1/proactivity/feed", request{query: map[string][]string{
		"limit": {"0"}, "cursor": {strings.Repeat("c", 1025)},
	}})
	want := []string{`greater_than_equal@["query","limit"]`, `string_too_long@["query","cursor"]`}
	if res.status != 422 || res.reason != apix.ReasonInvalidRequest || !equal(issues(t, res.body), want) {
		t.Fatalf("feed = %d %s", res.status, res.body)
	}
}

const goodOutcome = `{"event_id":"6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a","action":"shown","surface":"ios","channel":"feed"}`

func TestOutcomeIsAcknowledgedAndNothingIsRecorded(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("POST", "/v1/proactivity/items/{item_id}/outcomes", request{
		path: map[string]string{"item_id": "item-1"}, header: map[string]string{"Content-Type": "application/json"}, body: goodOutcome,
	})
	if res.status != 200 || res.body != `{"item_id":"item-1","recorded":false,"acted_24h":false,"negative":false}` {
		t.Fatalf("outcome = %d %s", res.status, res.body)
	}
}

func TestOutcomeRefusesAnInvalidBodyAsFastAPIDoes(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name, contentType, body string
		reason                  apix.Reason
		want                    []string
	}{
		{"a missing field and an extra one", "application/json", `{"event_id":"6f1c2a54-3f0e-4a57-9a3e-2b1f0c9d8e7a","action":"shown","surface":"ios","x":1}`,
			apix.ReasonInvalidRequest, []string{`missing@["body","channel"]`, `extra_forbidden@["body","x"]`}},
		{"no body", "application/json", "", apix.ReasonInvalidRequest, []string{`missing@["body"]`}},
		{"a body that is not JSON", "application/json", "{", apix.ReasonBadJSON, []string{`json_invalid@["body",1]`}},
		{"a body sent as text", "text/plain", goodOutcome, apix.ReasonInvalidRequest, []string{`model_attributes_type@["body"]`}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			res := newRig(t).do("POST", "/v1/proactivity/items/{item_id}/outcomes", request{
				path: map[string]string{"item_id": "item-1"}, header: map[string]string{"Content-Type": c.contentType}, body: c.body,
			})
			if res.status != 422 || res.reason != c.reason || !equal(issues(t, res.body), c.want) {
				t.Fatalf("outcome = %d %s %s", res.status, res.reason, res.body)
			}
		})
	}
}

func liveSnapshot() rules.FlagSnapshot {
	return rules.FlagSnapshot{Configured: true, Loaded: true, Version: 7, Age: time.Minute, Rules: []rules.FlagRule{
		{Key: "z-web", Active: true, Rollout: 100, Surfaces: []string{"web-app"}},
		{Key: "b-variant", Active: true, Rollout: 100, Variant: "test", Payload: `{"n":1}`, Surfaces: []string{"mobile"}},
		{Key: "a-off", Surfaces: []string{"mobile", "macos"}},
		{Key: "c-ios", Active: true, Rollout: 100, Platforms: []string{"ios"}, Surfaces: []string{"mobile"}},
		{Key: "mobile-batch-upload-hold", Active: true, Rollout: 100, Surfaces: []string{"mobile"}},
	}}
}

func TestFlagsListsTheSurfacesFlagsInKeyOrder(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	r.ports.Flags = flagStore{snap: liveSnapshot()}
	res := r.do("GET", "/v1/flags", request{query: map[string][]string{"surface": {"mobile"}}})
	want := `{"version":7,"flags":[` +
		`{"key":"a-off","enabled":false,"variant":null,"payload_json":null},` +
		`{"key":"b-variant","enabled":true,"variant":"test","payload_json":"{\"n\":1}"},` +
		`{"key":"c-ios","enabled":false,"variant":null,"payload_json":null},` +
		`{"key":"mobile-batch-upload-hold","enabled":true,"variant":null,"payload_json":null}]}`
	if res.status != 200 || res.body != want {
		t.Fatalf("flags = %d %s", res.status, res.body)
	}
}

func TestFlagsReadsThePlatformAndBuildHeaders(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	r.ports.Flags = flagStore{snap: liveSnapshot()}
	r.ports.Config.HoldIOSMinBuild = "100"
	enabled := func(header map[string]string) map[string]bool {
		res := r.do("GET", "/v1/flags", request{query: map[string][]string{"surface": {"mobile"}}, header: header})
		var decoded struct {
			Flags []struct {
				Key     string `json:"key"`
				Enabled bool   `json:"enabled"`
			} `json:"flags"`
		}
		if err := json.Unmarshal([]byte(res.body), &decoded); err != nil {
			t.Fatalf("flags body %q: %v", res.body, err)
		}
		out := map[string]bool{}
		for _, flag := range decoded.Flags {
			out[flag.Key] = flag.Enabled
		}
		return out
	}
	if got := enabled(map[string]string{"X-App-Platform": "ios", "X-App-Build": "120"}); !got["c-ios"] || !got["mobile-batch-upload-hold"] {
		t.Errorf("iOS build 120 with minimum 100: %v; want the iOS flag and the hold on", got)
	}
	if got := enabled(map[string]string{"X-App-Platform": "ios", "X-App-Build": "99"}); !got["c-ios"] || got["mobile-batch-upload-hold"] {
		t.Errorf("iOS build 99 with minimum 100: %v; want the hold off", got)
	}
	if got := enabled(map[string]string{"X-App-Platform": "android"}); got["c-ios"] || !got["mobile-batch-upload-hold"] {
		t.Errorf("android: %v; want the iOS flag off and the hold on (the build gate is iOS only)", got)
	}
}

func TestFlagsAnswersNullVersionAndNoFlagsWhenTheSnapshotMayNotBeServed(t *testing.T) {
	t.Parallel()
	stale := liveSnapshot()
	stale.Age = DefaultFlagsMaxAge + time.Second
	cases := []struct {
		name   string
		snap   rules.FlagSnapshot
		reason apix.Reason
	}{
		{"no flag store is configured", rules.FlagSnapshot{}, ReasonFlagsUnconfigured},
		{"the store has never been read", rules.FlagSnapshot{Configured: true}, ReasonFlagsUnreadable},
		{"the store has not confirmed the snapshot for over ten minutes", stale, ReasonFlagsStale},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			r := newRig(t)
			r.ports.Flags = flagStore{snap: c.snap}
			res := r.do("GET", "/v1/flags", request{query: map[string][]string{"surface": {"mobile"}}})
			if res.status != 200 || res.body != `{"version":null,"flags":[]}` {
				t.Fatalf("flags = %d %s", res.status, res.body)
			}
			state := rules.ServeSnapshot(c.snap.Configured, c.snap.Loaded, c.snap.Age, DefaultFlagsMaxAge)
			if got := flagsReason(state); got != c.reason {
				t.Fatalf("reason = %s, want %s", got, c.reason)
			}
		})
	}
	if flagsReason(rules.SnapshotLive) != apix.ReasonOK {
		t.Fatal("a live snapshot is counted as ok")
	}
}

func TestFlagsRefusesAMissingOrUnknownSurface(t *testing.T) {
	t.Parallel()
	for query, want := range map[string]string{"": `missing@["query","surface"]`, "ios": `literal_error@["query","surface"]`} {
		req := request{}
		if query != "" {
			req.query = map[string][]string{"surface": {query}}
		}
		if res := newRig(t).do("GET", "/v1/flags", req); res.status != 422 || !equal(issues(t, res.body), []string{want}) {
			t.Errorf("surface %q = %d %s", query, res.status, res.body)
		}
	}
}

func TestRolloutBucketAndMapCacheKeyMatchPython(t *testing.T) {
	t.Parallel()
	var hashes []struct {
		Key, UID, Bucket string
	}
	readJSON(t, "rules/testdata/rollout_hash.json", &hashes)
	for _, v := range hashes {
		want, err := strconv.ParseFloat(v.Bucket, 64)
		if err != nil {
			t.Fatal(err)
		}
		if got := rolloutBucket(v.Key, v.UID); got != want {
			t.Errorf("rolloutBucket(%q, %q) = %v, Python %v", v.Key, v.UID, got, want)
		}
	}
	var pins []struct {
		OK           bool
		Payload, Key string
	}
	readJSON(t, "rules/testdata/pins.json", &pins)
	for _, v := range pins {
		if v.OK && mapCacheKey(v.Payload) != v.Key {
			t.Errorf("mapCacheKey(%s) = %s, Python %s", v.Payload, mapCacheKey(v.Payload), v.Key)
		}
	}
}

func readJSON(t *testing.T, path string, into any) {
	t.Helper()
	raw, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, into); err != nil {
		t.Fatal(err)
	}
}

func TestTrendsListsKnownCategoriesWithTheirTopicsMostMentionedFirst(t *testing.T) {
	t.Parallel()
	r := newRig(t)
	r.ports.Trends = trendStore{
		categories: []rules.TrendCategory{
			{ID: "cat-1", Category: "ceo", Type: "best", CreatedAt: "2024-05-01T12:00:00+00:00"},
			{ID: "cat-2", Category: "sports", Type: "best"},
			{Category: "company", Type: "worst"},
			{ID: "cat-4", Category: "company"},
		},
		topics: map[string][]rules.TrendTopic{
			"cat-1": {{ID: "t1", Topic: "Tim Cook", Memories: 1}, {ID: "t2", Topic: "Sam Altman", Memories: 3}, {ID: "t3", Topic: "nobody", Memories: 9}},
		},
	}
	want := `[{"id":"cat-1","category":"ceo","type":"best","created_at":"2024-05-01T12:00:00+00:00","topics":[` +
		`{"id":"t2","topic":"Sam Altman","memories_count":3},{"id":"t1","topic":"Tim Cook","memories_count":1}]},` +
		`{"id":"cat-4","category":"company","topics":[]}]`
	if res := r.do("GET", "/v1/trends", request{}); res.status != 200 || res.body != want {
		t.Fatalf("trends = %d %s", res.status, res.body)
	}
	if res := newRig(t).do("GET", "/v1/trends", request{}); res.body != `[]` {
		t.Fatalf("no categories = %s; want an empty list", res.body)
	}
}

func TestTrendsStoreFailureIs500NotAShorterList(t *testing.T) {
	t.Parallel()
	for _, failOn := range []string{"categories", "cat-1"} {
		r := newRig(t)
		r.ports.Trends = trendStore{categories: []rules.TrendCategory{{ID: "cat-1", Category: "ceo"}}, failOn: failOn}
		res := r.do("GET", "/v1/trends", request{})
		if res.status != 500 || res.reason != ReasonTrendsUnreadable || res.body != `{"detail":"Internal Server Error"}` {
			t.Errorf("failure on %s = %d %s %s", failOn, res.status, res.reason, res.body)
		}
	}
}

func TestMetricsServesTheExpositionAsText(t *testing.T) {
	t.Parallel()
	res := newRig(t).do("GET", "/metrics", request{})
	if res.status != 200 || res.body != "up 1\n" || res.header["Content-Type"] != "text/plain; version=0.0.4; charset=utf-8" {
		t.Fatalf("metrics = %d %q %v", res.status, res.body, res.header)
	}
	r := newRig(t)
	r.ports.Metrics = metricsSource{err: errStore}
	if res := r.do("GET", "/metrics", request{}); res.status != 500 || res.reason != ReasonMetricsUnreadable {
		t.Fatalf("unreadable registry = %d %s", res.status, res.reason)
	}
}

func TestMetricsVerifierAcceptsOnlyTheConfiguredBearerSecret(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name, secret, header string
		ok                   bool
	}{
		{"the secret as a bearer token is accepted", "s3cret-value", "Bearer s3cret-value", true},
		{"the scheme is case-insensitive", "s3cret-value", "bearer s3cret-value", true},
		{"a wrong token is refused", "s3cret-value", "Bearer other", false},
		{"a prefix of the secret is refused", "s3cret-value", "Bearer s3cret", false},
		{"another scheme is refused", "s3cret-value", "Basic s3cret-value", false},
		{"no header is refused", "s3cret-value", "", false},
		{"no configured secret refuses everything, even an empty token", "", "Bearer ", false},
		{"a non-ASCII token is refused, not a server error", "s3cret-value", "Bearer s3crét-value", false},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			in := apix.Input{Header: func(name string) string {
				if name == "Authorization" {
					return c.header
				}
				return ""
			}}
			principal, refused := metricsVerifier(c.secret)(in, time.Time{})
			if (refused == nil) != c.ok {
				t.Fatalf("verifier = %+v, %v; want ok=%v", principal, refused, c.ok)
			}
			if refused != nil && (refused.Status != 401 || refused.Detail != "Unauthorized" || refused.Reason != apix.ReasonUnauthenticated) {
				t.Fatalf("refusal = %+v; want 401 Unauthorized", refused)
			}
			if refused == nil && (principal.Class != apix.AuthSignedToken || principal.Tenant != "") {
				t.Fatalf("principal = %+v; want a service principal with no tenant", principal)
			}
		})
	}
}
