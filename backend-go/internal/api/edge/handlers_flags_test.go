package edge

import (
	"encoding/json"
	"os"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/edge/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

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

func TestFlagsIgnoreRepeatedHeadersIndependently(t *testing.T) {
	t.Parallel()
	for _, repeated := range []string{"X-App-Platform", "X-App-Build"} {
		headers := map[string]string{"X-App-Platform": "ios", "X-App-Build": "120"}
		in := apix.Input{
			Query:  func(string) []string { return []string{"mobile"} },
			Header: func(name string) string { return headers[name] },
			HeaderValues: func(name string) []string {
				if name == repeated {
					return []string{headers[name], headers[name]}
				}
				return []string{headers[name]}
			},
		}
		got, err := decodeFlags(in)
		delete(headers, repeated)
		if err != nil || got.platform != headers["X-App-Platform"] || got.appBuild != headers["X-App-Build"] {
			t.Errorf("repeated %s: got %+v, %v, want only %v", repeated, got, err, headers)
		}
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
			if res.status != 200 || res.reason != c.reason || res.body != `{"version":null,"flags":[]}` {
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
