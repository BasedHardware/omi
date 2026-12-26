package apitest

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// recorded is what PyYAML and the Python module made of the two files this package reads,
// from ../testdata/python_vectors.json.
type recorded struct {
	Manifest struct {
		SHA256    string `json:"sha256"`
		Canonical string `json:"canonical_sha256"`
		Routes    int    `json:"routes"`
	} `json:"manifest"`
	RatePolicies struct {
		SHA256   string           `json:"sha256"`
		Policies map[string][]int `json:"policies"`
	} `json:"rate_policies"`
}

func loadRecorded(t *testing.T) recorded {
	t.Helper()
	data, err := os.ReadFile("../testdata/python_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v recorded
	if err := json.Unmarshal(data, &v); err != nil || v.Manifest.Canonical == "" || len(v.RatePolicies.Policies) == 0 {
		t.Fatalf("python_vectors.json has no manifest or rate-policy digest (%v)", err)
	}
	return v
}

func digest(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

// canon restates a parsed document the way the recorder restated PyYAML's: every scalar as
// its text, and YAML's null as null.
func canon(value any) any {
	switch v := value.(type) {
	case map[string]any:
		out := make(map[string]any, len(v))
		for key, item := range v {
			out[key] = canon(item)
		}
		return out
	case []any:
		out := make([]any, len(v))
		for i, item := range v {
			out[i] = canon(item)
		}
		return out
	case string:
		if v == "null" || v == "~" || v == "" {
			return nil
		}
		return v
	}
	return value
}

// The manifest reader has no YAML library behind it. This compares its reading of
// backend/route_policy_manifest.yaml with PyYAML's (yaml.safe_load, recorded as
// manifest.canonical_sha256): the same document, key for key and scalar for scalar.
func TestManifestParsesLikePyYAML(t *testing.T) {
	t.Parallel()
	v := loadRecorded(t)
	root, err := repoRoot()
	if err != nil {
		t.Fatal(err)
	}
	src, err := os.ReadFile(filepath.Join(root, manifestPath))
	if err != nil {
		t.Fatal(err)
	}
	doc, err := parseYAMLSubset(src)
	if err != nil {
		t.Fatalf("the manifest uses YAML outside the supported subset: %v", err)
	}
	entries, err := loadManifest(root)
	if err != nil || len(entries) < 300 {
		t.Fatalf("loadManifest: %d HTTP entries (%v)", len(entries), err)
	}
	if digest(src) != v.Manifest.SHA256 {
		// The manifest moved on since the vectors were recorded. PyYAML's reading of the
		// new file is not known here, so only the shape above is checked; re-running
		// testdata/python_vectors.py restores the comparison.
		t.Logf("%s changed since the vectors were recorded: the PyYAML comparison did not run", manifestPath)
		return
	}
	var buf bytes.Buffer
	encoder := json.NewEncoder(&buf)
	encoder.SetEscapeHTML(false)
	if err := encoder.Encode(canon(doc)); err != nil {
		t.Fatal(err)
	}
	if got := digest(bytes.TrimSuffix(buf.Bytes(), []byte("\n"))); got != v.Manifest.Canonical {
		t.Fatalf("the subset reader and PyYAML read the manifest differently (canonical digest %s, PyYAML %s)", got, v.Manifest.Canonical)
	}
	top, isMap := doc.(map[string]any)
	if !isMap {
		t.Fatalf("the manifest's top level is %T", doc)
	}
	if routes, isList := top["routes"].([]any); !isList || len(routes) != v.Manifest.Routes {
		t.Fatalf("%d routes, PyYAML read %d", len(routes), v.Manifest.Routes)
	}
}

// Every construct the reader does not support is an error naming the line, never a
// half-read document.
func TestYAMLSubsetRefusesWhatItDoesNotRead(t *testing.T) {
	t.Parallel()
	refused := map[string]string{
		"a tab":                 "a:\n\tb: 1\n",
		"a block scalar":        "a: |\n  text\n",
		"a folded scalar":       "a: >\n  text\n",
		"a tag":                 "a: !!str 1\n",
		"a trailing comment":    "a: 1 # note\n",
		"an escape in quotes":   `a: "x\ny"` + "\n",
		"an unknown alias":      "a: *missing\n",
		"a second document":     "a: 1\n---\nb: 2\n",
		"a duplicate key":       "a: 1\na: 2\n",
		"bad indentation":       "a:\n    b: 1\n  c: 2\n",
		"an unterminated flow":  "a: [1, 2\n",
		"an empty document":     "# only a comment\n",
		"a complex key":         "? a\n: 1\n",
		"a directive":           "%YAML 1.2\na: 1\n",
		"a multi-line flow map": "a: {b: 1,\n  c: 2}\n",
	}
	for name, src := range refused {
		if value, err := parseYAMLSubset([]byte(src)); err == nil {
			t.Errorf("%s was read as %#v", name, value)
		}
	}
	read := map[string]string{
		"a: 1\nb:\n  - x\n  - y\n":                                 `{"a":"1","b":["x","y"]}`,
		"a: {b: 1, c: [x, 'y z']}\n":                               `{"a":{"b":"1","c":["x","y z"]}}`,
		"base: &base\n  x: 1\n  y: 2\nuse:\n  <<: *base\n  y: 3\n": `{"base":{"x":"1","y":"2"},"use":{"x":"1","y":"3"}}`,
		"- a: 1\n  b: 2\n- a: 3\n":                                 `[{"a":"1","b":"2"},{"a":"3"}]`,
		"a: \"quoted: text\"\nb: []\nc: {}\n":                      `{"a":"quoted: text","b":[],"c":{}}`,
	}
	for src, want := range read {
		value, err := parseYAMLSubset([]byte(src))
		if err != nil {
			t.Errorf("%q: %v", src, err)
			continue
		}
		got, err := json.Marshal(value)
		if err != nil || string(got) != want {
			t.Errorf("%q read as %s (%v), want %s", src, got, err, want)
		}
	}
}

// Reproduces RATE_POLICIES, backend/utils/rate_limit_config.py: every policy the regular
// expression reads has the numbers the imported Python module has, and the policies it
// cannot read (their numbers are expressions) are few and named.
func TestRatePoliciesParseLikePython(t *testing.T) {
	t.Parallel()
	v := loadRecorded(t)
	root, err := repoRoot()
	if err != nil {
		t.Fatal(err)
	}
	limits, err := loadRatePolicies(root)
	if err != nil {
		t.Fatal(err)
	}
	src, err := os.ReadFile(filepath.Join(root, ratePolicyPath))
	if err != nil {
		t.Fatal(err)
	}
	if digest(src) != v.RatePolicies.SHA256 {
		t.Logf("%s changed since the vectors were recorded: the comparison with the Python module did not run", ratePolicyPath)
		return
	}
	var unread []string
	for name, python := range v.RatePolicies.Policies {
		got, literal := limits[name]
		if !literal {
			unread = append(unread, name)
			continue
		}
		if got.max != python[0] || got.window != time.Duration(python[1])*time.Second {
			t.Errorf("%s: read %d per %s, Python has %d per %ds", name, got.max, got.window, python[0], python[1])
		}
	}
	for name := range limits {
		if _, known := v.RatePolicies.Policies[name]; !known {
			t.Errorf("%s was read from the source but is not in Python's RATE_POLICIES", name)
		}
	}
	// A policy whose numbers are an expression is not compared by CheckPolicies; it says so
	// in the test log. Keep the set small enough to review by hand.
	if len(unread) > 5 {
		t.Errorf("%d policies are not literal and so not comparable: %s", len(unread), strings.Join(unread, ", "))
	}
	t.Logf("policies not comparable (expressions): %v", unread)
}

// recorder is a testing.TB that keeps what a check reports instead of failing the test.
type recorder struct {
	testing.TB
	errors []string
	notes  []string
	fatal  bool
}

func (r *recorder) Helper()           {}
func (r *recorder) Error(args ...any) { r.errors = append(r.errors, fmt.Sprint(args...)) }
func (r *recorder) Errorf(f string, args ...any) {
	r.errors = append(r.errors, fmt.Sprintf(f, args...))
}
func (r *recorder) Logf(f string, args ...any) { r.notes = append(r.notes, fmt.Sprintf(f, args...)) }
func (r *recorder) Fatal(args ...any) {
	r.fatal = true
	r.errors = append(r.errors, fmt.Sprint(args...))
}

func nothing(context.Context, apix.Call, apix.Input) (apix.Output, error) { return apix.Output{}, nil }

// manifestUnit is a unit whose one route restates the manifest's entry for
// POST /v1/conversations/with-tasks/page, which names a literal rate policy.
func manifestUnit(edit func(*apix.Route)) apix.Unit {
	route := apix.Route{
		Method: "POST", Pattern: "/v1/conversations/with-tasks/page", Handle: nothing,
		Policy: apix.Policy{
			Auth:     []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
			Deletion: apix.GateEnforced,
			RateLimit: apix.RateLimit{
				Name: "conversations:search", Subject: apix.SubjectUID, Max: 60, Window: time.Hour, Outage: apix.OutageAllow,
			},
			Timeout: apix.TimeoutDefault, MaxBodyBytes: 1 << 16,
			Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
		},
	}
	if edit != nil {
		edit(&route)
	}
	return apix.Unit{Name: "conversations", Routes: []apix.Route{route}, Reasons: []apix.Reason{"conversation_not_found"}}
}

// D4. CheckPolicies holds a unit's Policy to the Python route policy manifest
// (backend/route_policy_manifest.yaml) and its limit to RATE_POLICIES
// (backend/utils/rate_limit_config.py): a faithful restatement passes, and each field that
// drifts is reported by name.
func TestCheckPoliciesAgainstTheManifest(t *testing.T) {
	t.Parallel()
	faithful := &recorder{TB: t}
	CheckPolicies(faithful, manifestUnit(nil))
	if len(faithful.errors) != 0 {
		t.Fatalf("a faithful policy was reported: %v", faithful.errors)
	}
	drifts := map[string]func(*apix.Route){
		"Auth is":           func(r *apix.Route) { r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser} },
		"RateLimit.Name":    func(r *apix.Route) { r.Policy.RateLimit.Name = "conversations:renamed" },
		"RateLimit.Subject": func(r *apix.Route) { r.Policy.RateLimit.Subject = apix.SubjectIP },
		"RateLimit.Outage":  func(r *apix.Route) { r.Policy.RateLimit.Outage = apix.OutageRefuse },
		"Timeout":           func(r *apix.Route) { r.Policy.Timeout = apix.TimeoutSyncJob },
		"Surface":           func(r *apix.Route) { r.Policy.Surface = apix.SurfaceDeveloperAPI },
		"DataDomain":        func(r *apix.Route) { r.Policy.DataDomain = apix.DomainMemories },
		"Deprecated":        func(r *apix.Route) { r.Policy.Deprecated = true },
		"Python's is":       func(r *apix.Route) { r.Policy.RateLimit.Max++ },
		"per 1m0s, Python":  func(r *apix.Route) { r.Policy.RateLimit.Window = time.Minute },
	}
	for want, edit := range drifts {
		drifted := &recorder{TB: t}
		CheckPolicies(drifted, manifestUnit(edit))
		if len(drifted.errors) != 1 || !strings.Contains(drifted.errors[0], want) {
			t.Errorf("a drift in %q was reported as %v", want, drifted.errors)
		}
	}
	// A route the manifest does not list is noted, not failed: its policy is first stated in Go.
	unlisted := &recorder{TB: t}
	CheckPolicies(unlisted, manifestUnit(func(r *apix.Route) {
		r.Pattern, r.Policy.RateLimit = "/v1/not-in-the-manifest", apix.NoRateLimit()
	}))
	if len(unlisted.errors) != 0 || len(unlisted.notes) != 1 || !strings.Contains(unlisted.notes[0], "first stated in Go") {
		t.Fatalf("an unlisted route: errors %v, notes %v", unlisted.errors, unlisted.notes)
	}
}

func TestCheckDeclarations(t *testing.T) {
	t.Parallel()
	CheckDeclarations(t, nil, 0)
	read := manifestUnit(func(r *apix.Route) { r.Policy.Effect = apix.EffectPureRead })
	CheckDeclarations(t, []Declaration{{Unit: read, ReadOnly: true}}, read.Series())
	other := manifestUnit(func(r *apix.Route) {
		r.Policy.Effect = apix.EffectMutation
		r.Policy.Timeout = apix.TimeoutSyncJob
	})
	other.Name = "other"
	failed := &recorder{TB: t}
	CheckDeclarations(failed, []Declaration{{Unit: read, ReadOnly: true}, {Unit: other, ReadOnly: true}}, read.Series()+other.Series()-1)
	problems := strings.Join(failed.errors, "\n")
	for _, want := range []string{"Timeout", "duplicate route", "series", "Effect"} {
		if !strings.Contains(problems, want) {
			t.Errorf("missing %q in %s", want, problems)
		}
	}
}

func TestDeclarationsRejectActivityOnReadOnlyUnits(t *testing.T) {
	t.Parallel()
	u := manifestUnit(func(r *apix.Route) {
		r.Policy.Effect = apix.EffectPureRead
		r.Policy.AuthActivity = apix.AuthWithActivityHooks
	})
	failed := &recorder{TB: t}
	CheckDeclarations(failed, []Declaration{{Unit: u, ReadOnly: true}}, u.Series())
	if !strings.Contains(strings.Join(failed.errors, "\n"), "AuthActivity") {
		t.Fatalf("missing activity error: %v", failed.errors)
	}
}

func TestTelemetryAdmissionContracts(t *testing.T) {
	t.Parallel()
	for _, path := range []string{"/email/unsubscribe", "/v1/telemetry/client/batches", "/v1/telemetry/fleet"} {
		key := "POST " + path
		entry := manifestPolicy{rateSubject: "uid"}
		r := apix.Route{Method: "POST", Pattern: path}
		r.Policy.RateLimit.Subject = apix.SubjectCustom
		if path == "/email/unsubscribe" {
			entry = manifestPolicy{mechanisms: []string{"public"}}
			r.Policy.Auth = []apix.AuthClass{apix.AuthSignedToken}
		}
		check := func() int {
			u := apix.Unit{Name: "telemetry", Routes: []apix.Route{r}}
			return len(policyProblems(u, map[string]manifestPolicy{key: entry}, nil, t.Logf))
		}
		if check() != 0 {
			t.Errorf("%s: rejected admission contract", key)
		}
		original := entry
		if path == "/email/unsubscribe" {
			entry.mechanisms = []string{"unknown"}
		} else {
			entry.rateSubject = "ip"
		}
		if check() == 0 {
			t.Errorf("%s: missed manifest drift", key)
		}
		entry = original
		if path == "/email/unsubscribe" {
			r.Policy.Auth = []apix.AuthClass{apix.AuthNone}
		} else {
			r.Policy.RateLimit.Subject = apix.SubjectUID
		}
		if check() == 0 {
			t.Errorf("%s: missed Go policy drift", key)
		}
	}
}
