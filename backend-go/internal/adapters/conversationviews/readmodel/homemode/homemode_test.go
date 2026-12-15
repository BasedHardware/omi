package homemode

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// oracleCase is one call recorded from Python's real route by testdata/oracle_test.py.
type oracleCase struct {
	Header       *string      `json:"header"`
	Continuation string       `json:"continuation"`
	Filter       string       `json:"filter"`
	Params       oracleParams `json:"params"`
	V3           bool         `json:"v3"`
	Held         bool         `json:"held"`
	Indexed      bool         `json:"indexed"`
	Cutoff       string       `json:"cutoff"` // "stored" | "none"
	Then         struct {
		Reader   string   `json:"reader"` // "legacy" | "indexed"
		Offset   *int     `json:"offset"`
		Cursor   *string  `json:"cursor"`
		ShowHeld bool     `json:"show_held"`
		Cutoff   string   `json:"cutoff"`
		Echo     *string  `json:"echo"`
		Asked    []string `json:"asked"`
	} `json:"then"`
}

// oracleParams are the query parameters a case sends; absent means Python's default.
type oracleParams struct {
	Offset           *int       `json:"offset"`
	Cursor           *string    `json:"cursor"`
	Statuses         *string    `json:"statuses"`
	IncludeDiscarded *bool      `json:"include_discarded"`
	Sources          *string    `json:"sources"`
	FolderID         *string    `json:"folder_id"`
	Starred          *bool      `json:"starred"`
	StartDate        *time.Time `json:"start_date"`
}

var (
	oracleCutoff = time.Date(2026, 12, 3, 4, 5, 6, 789000000, time.UTC)
	oracleNow    = time.Date(2026, 12, 15, 4, 0, 0, 0, time.UTC)
)

func (c oracleCase) name() string {
	h := "absent"
	if c.Header != nil {
		h = *c.Header
	}
	return fmt.Sprintf("home-%s-%s-%s-v3=%t-held=%t-indexed=%t-cutoff=%s", c.Filter, h, c.Continuation, c.V3, c.Held, c.Indexed, c.Cutoff)
}

func (c oracleCase) request() readmodel.ListRequest {
	r := readmodel.ListRequest{Owner: "owner-1", Limit: 50, Statuses: []string{"processing", "completed"},
		HomeModeHeader: c.Header, Now: oracleNow}
	p := c.Params
	if p.Offset != nil {
		r.Offset = *p.Offset
	}
	r.Cursor, r.FolderID, r.Starred, r.Start = p.Cursor, p.FolderID, p.Starred, p.StartDate
	if p.Statuses != nil {
		s := *p.Statuses
		if s == "" {
			s = "processing,completed" // Python's empty-filter default
		}
		r.Statuses = splitRaw(s)
	}
	if p.IncludeDiscarded != nil {
		r.IncludeDiscarded = *p.IncludeDiscarded
	}
	if p.Sources != nil {
		r.Sources = splitList(*p.Sources)
	}
	return r
}

func splitRaw(s string) []string {
	var out []string
	start := 0
	for i := range len(s) {
		if s[i] == ',' {
			out, start = append(out, s[start:i]), i+1
		}
	}
	return append(out, s[start:])
}

func (c oracleCase) facts() Facts {
	f := Facts{V3: c.V3, HeldOut: c.Held, Indexed: c.Indexed}
	if c.Cutoff == "stored" {
		at := oracleCutoff
		f.Cutoff = &at
	}
	return f
}

func loadOracle(t *testing.T) []oracleCase {
	t.Helper()
	raw, err := os.ReadFile("testdata/oracle.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []oracleCase
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.DisallowUnknownFields() // a parameter the Go request does not map fails the test
	if err := decoder.Decode(&cases); err != nil {
		t.Fatal(err)
	}
	if len(cases) < 14 {
		t.Fatalf("oracle has %d cases, want at least 14", len(cases))
	}
	return cases
}

// TestResolveMatchesPython: every recorded read_page decision, with every fact given.
func TestResolveMatchesPython(t *testing.T) {
	for _, c := range loadOracle(t) {
		t.Run(c.name(), func(t *testing.T) {
			r := c.request()
			m := Resolve(r, c.facts())
			checkMode(t, c, r, m)
		})
	}
}

func checkMode(t *testing.T, c oracleCase, r readmodel.ListRequest, m readmodel.HomeMode) {
	t.Helper()
	if m.Arm != c.Then.Reader {
		t.Fatalf("arm %q, python read %q", m.Arm, c.Then.Reader)
	}
	if m.ShowHeld != c.Then.ShowHeld {
		t.Errorf("show_held %t, python %t", m.ShowHeld, c.Then.ShowHeld)
	}
	offset, cursor := r.Offset, r.Cursor
	if m.Restart {
		offset, cursor = 0, nil
	}
	if !equalPtr(cursor, c.Then.Cursor) {
		t.Errorf("cursor %v, python %v", deref(cursor), deref(c.Then.Cursor))
	}
	if m.Arm == "legacy" && (c.Then.Offset == nil || offset != *c.Then.Offset) {
		t.Errorf("offset %d, python %v", offset, c.Then.Offset)
	}
	if m.Arm == "indexed" && (m.Cutoff == nil || !m.Cutoff.Equal(oracleCutoff)) {
		t.Errorf("cutoff %v, python %s", m.Cutoff, c.Then.Cutoff)
	}
	if m.Arm == "legacy" && m.Cutoff != nil {
		t.Errorf("legacy arm carries cutoff %v", m.Cutoff)
	}
	if m.Echo != (c.Then.Echo != nil) || (m.Echo && *c.Then.Echo != m.Arm) {
		t.Errorf("echo %t/%q, python %v", m.Echo, m.Arm, deref(c.Then.Echo))
	}
	if m.V3Home != (m.DefaultHome && c.V3 && !c.Held) {
		t.Errorf("v3 home %t", m.V3Home)
	}
}

// TestReadFactsAsksWhatPythonAsks drives the same cases through ReadFacts' branch logic: it
// must ask the same questions, in the same order, and the facts it returns must resolve to
// Python's decision. Each question is marked by the first switch it reads.
func TestReadFactsAsksWhatPythonAsks(t *testing.T) {
	marks := map[string]string{EnvV3: "v3", EnvV3Holdout: "held", EnvIndexEnabled: "indexed", EnvIndexWriterSet: "cutoff"}
	for _, c := range loadOracle(t) {
		t.Run(c.name(), func(t *testing.T) {
			var asked []string
			env := map[string]string{
				EnvV3Stage: "all", EnvRolloutStage: "prod", EnvIndexStage: "beta",
				EnvIndexWriterSet: "2026-12-02T05:15:00Z",
			}
			getenv := func(key string) string {
				if mark, ok := marks[key]; ok {
					asked = append(asked, mark)
				}
				return env[key]
			}
			rd := reads{
				exists: func(key string) bool {
					switch key {
					case "conversations_v3:client_capable:owner-1":
						return c.V3
					case "episodes:client_seen:owner-1":
						return c.Indexed
					}
					t.Fatalf("unexpected key %q", key)
					return false
				},
				cohorts: func() (map[string]any, bool, error) {
					return map[string]any{"cohorts": map[string]any{
						"prod": map[string]any{"conversations-v3-holdout": c.Held},
					}}, true, nil
				},
				cutoff: func() (map[string]any, bool, error) {
					if c.Cutoff != "stored" {
						return nil, false, nil
					}
					return map[string]any{"cutoff": oracleCutoff, "version": int64(1)}, true, nil
				},
			}
			r := c.request()
			f := readFacts(r, getenv, rd)
			if !slices.Equal(asked, c.Then.Asked) && (len(asked) > 0 || len(c.Then.Asked) > 0) {
				t.Fatalf("asked %v, python asked %v", asked, c.Then.Asked)
			}
			checkMode(t, c, r, Resolve(r, f))
			if c.Cutoff != "stored" && f.CutoffRead != "" && f.CutoffRead != CutoffMissing {
				t.Errorf("absent cutoff read as %q", f.CutoffRead)
			}
		})
	}
}

// TestMissingCutoffAnswersLegacy is the owner's ruling (SCA-9191): Go never creates the cutoff.
// Python would certify one here and answer indexed.
func TestMissingCutoffAnswersLegacy(t *testing.T) {
	auto := "auto"
	r := readmodel.ListRequest{Owner: "owner-1", Statuses: []string{"processing", "completed"}, HomeModeHeader: &auto, Now: oracleNow}
	env := func(key string) string {
		return map[string]string{EnvV3Stage: "all", EnvIndexOwners: "owner-1", EnvIndexWriterSet: "2026-12-02T05:15:00Z"}[key]
	}
	rd := reads{
		exists:  func(string) bool { return true },
		cohorts: func() (map[string]any, bool, error) { return nil, false, nil },
		cutoff:  func() (map[string]any, bool, error) { return nil, false, nil },
	}
	f := readFacts(r, env, rd)
	if f.CutoffRead != CutoffMissing || f.Cutoff != nil || !f.Indexed {
		t.Fatalf("facts %+v", f)
	}
	m := Resolve(r, f)
	if m.Arm != "legacy" || !m.Echo || m.Restart || !m.V3Home {
		t.Fatalf("mode %+v", m)
	}
}

func TestCutoffOutcomes(t *testing.T) {
	fence := "2026-12-02T05:15:00Z"
	fenceAt := time.Date(2026, 12, 2, 5, 15, 0, 0, time.UTC)
	early := time.Date(2026, 11, 1, 0, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		name   string
		fence  string
		now    time.Time
		fields map[string]any
		found  bool
		err    error
		want   *time.Time
		out    CutoffOutcome
		reads  int
	}{
		{name: "no-fence", now: oracleNow, out: CutoffUnfenced},
		{name: "naive-fence", fence: "2026-12-02T05:15:00", now: oracleNow, out: CutoffUnfenced},
		{name: "before-fence", fence: fence, now: fenceAt.Add(-time.Second), out: CutoffUnfenced},
		{name: "stored", fence: fence, now: oracleNow, fields: map[string]any{"cutoff": oracleCutoff}, found: true, want: &oracleCutoff, out: CutoffStored, reads: 1},
		{name: "raised-to-fence", fence: fence, now: oracleNow, fields: map[string]any{"cutoff": early}, found: true, want: &fenceAt, out: CutoffStored, reads: 1},
		{name: "absent", fence: fence, now: oracleNow, out: CutoffMissing, reads: 1},
		{name: "malformed", fence: fence, now: oracleNow, fields: map[string]any{"cutoff": "2026-12-03"}, found: true, out: CutoffMissing, reads: 1},
		{name: "read-error", fence: fence, now: oracleNow, err: errors.New("unavailable"), out: CutoffError, reads: 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			reads := 0
			o := owner{id: "owner-1", env: func(string) string { return tc.fence }, rd: readsCutoff(func() (map[string]any, bool, error) {
				reads++
				return tc.fields, tc.found, tc.err
			})}
			got, out := o.cutoff(tc.now)
			if out != tc.out || reads != tc.reads || !equalTime(got, tc.want) {
				t.Fatalf("cutoff %v %q after %d reads, want %v %q after %d", got, out, reads, tc.want, tc.out, tc.reads)
			}
		})
	}
}

func readsCutoff(fn func() (map[string]any, bool, error)) reads { return reads{cutoff: fn} }

func TestV3Admission(t *testing.T) {
	for _, tc := range []struct {
		name          string
		env           map[string]string
		seen, capable bool
		doc           map[string]any
		docErr        error
		want          bool
		wantHeld      bool
		reads         int
	}{
		{name: "off", reads: 0, env: map[string]string{EnvV3: " OFF "}, capable: true},
		{name: "false-is-not-off", reads: 1, env: map[string]string{EnvV3: "false", EnvV3Stage: "all"}, capable: true, want: true},
		{name: "beta-default-seen-capable", reads: 1, seen: true, capable: true, want: true},
		{name: "beta-capable-not-seen", reads: 1, capable: true},
		{name: "all-capable", reads: 1, env: map[string]string{EnvV3Stage: "All"}, capable: true, want: true},
		{name: "cohort-member", reads: 1, env: map[string]string{EnvV3Stage: "none", EnvRolloutStage: "prod"},
			doc: cohorts("prod", "conversations-v3", true), want: true},
		{name: "cohort-other-env", reads: 1, env: map[string]string{EnvV3Stage: "none", EnvRolloutStage: "prod"},
			doc: cohorts("dev", "conversations-v3", true)},
		{name: "cohort-default-env-local", reads: 1, env: map[string]string{EnvV3Stage: "none"},
			doc: cohorts("local", "conversations-v3", true), want: true},
		{name: "cohort-invalid-env", reads: 1, env: map[string]string{EnvV3Stage: "none", EnvRolloutStage: "staging"},
			doc: cohorts("staging", "conversations-v3", true)},
		{name: "allowlist", reads: 1, env: map[string]string{EnvV3Stage: "none", EnvV3Allowlist: " x , owner-1 "}, want: true},
		{name: "listed-false-beats-allowlist", reads: 1, env: map[string]string{EnvV3Stage: "none", EnvRolloutStage: "prod", EnvV3Allowlist: "owner-1"},
			doc: cohorts("prod", "conversations-v3", false)},
		{name: "malformed-doc-denies-allowlist", reads: 1, env: map[string]string{EnvV3Stage: "none", EnvV3Allowlist: "owner-1"},
			doc: map[string]any{"cohorts": map[string]any{"prod": map[string]any{"x": "yes"}}}},
		{name: "doc-without-cohorts-denies", reads: 1, env: map[string]string{EnvV3Stage: "none", EnvV3Allowlist: "owner-1"},
			doc: map[string]any{"other": true}},
		{name: "read-error-denies", reads: 1, env: map[string]string{EnvV3Stage: "none", EnvV3Allowlist: "owner-1"}, docErr: errors.New("timeout")},
		{name: "held-out", reads: 1, env: map[string]string{EnvV3Stage: "all", EnvRolloutStage: "prod"}, capable: true,
			doc: cohorts("prod", "conversations-v3-holdout", true), want: true, wantHeld: true},
		{name: "holdout-switch-off", reads: 0, env: map[string]string{EnvV3Stage: "all", EnvRolloutStage: "prod", EnvV3Holdout: "no"}, capable: true,
			doc: cohorts("prod", "conversations-v3-holdout", true), want: true},
		{name: "holdout-unknown-admits", reads: 1, env: map[string]string{EnvV3Stage: "all"}, capable: true, docErr: errors.New("timeout"),
			want: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			docReads := 0
			o := owner{id: "owner-1", env: func(k string) string { return tc.env[k] }, rd: reads{
				exists: func(key string) bool {
					return (key == "episodes:client_seen:owner-1" && tc.seen) || (key == "conversations_v3:client_capable:owner-1" && tc.capable)
				},
				cohorts: func() (map[string]any, bool, error) {
					docReads++
					return tc.doc, tc.doc != nil, tc.docErr
				},
			}}
			if got := o.v3Enabled(); got != tc.want {
				t.Fatalf("v3 %t, want %t", got, tc.want)
			}
			if tc.want {
				if got := o.heldOut(); got != tc.wantHeld {
					t.Fatalf("held %t, want %t", got, tc.wantHeld)
				}
			}
			if docReads != tc.reads {
				t.Fatalf("membership read %d times, want %d", docReads, tc.reads)
			}
		})
	}
}

func cohorts(env, name string, member bool) map[string]any {
	return map[string]any{"cohorts": map[string]any{env: map[string]any{name: member}}}
}

func TestIndexAdmission(t *testing.T) {
	for _, tc := range []struct {
		name string
		env  map[string]string
		seen bool
		want bool
	}{
		{name: "default-off"},
		{name: "owner-listed", env: map[string]string{EnvIndexOwners: "a, owner-1"}, want: true},
		{name: "kill-switch", env: map[string]string{EnvIndexOwners: "owner-1", EnvIndexEnabled: "Off"}},
		{name: "kill-switch-unknown-word-stays-on", env: map[string]string{EnvIndexOwners: "owner-1", EnvIndexEnabled: "maybe"}, want: true},
		{name: "percent-100", env: map[string]string{EnvIndexPercent: "100"}, want: true},
		{name: "percent-garbage", env: map[string]string{EnvIndexPercent: "lots"}},
		{name: "beta-stage-seen", env: map[string]string{EnvIndexStage: " BETA "}, seen: true, want: true},
		{name: "beta-stage-not-seen", env: map[string]string{EnvIndexStage: "beta"}},
		{name: "seen-without-stage", seen: true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			o := owner{id: "owner-1", env: func(k string) string { return tc.env[k] }, rd: reads{
				exists: func(key string) bool { return key == "episodes:client_seen:owner-1" && tc.seen },
			}}
			if got := o.indexEnabled(); got != tc.want {
				t.Fatalf("indexed %t, want %t", got, tc.want)
			}
		})
	}
}

// Python: hashlib.sha256(f'{salt}:{uid}'.encode()).digest()[:4] as a big-endian int / 2**32 * 100.
func TestBucketMatchesPython(t *testing.T) {
	for uid, want := range map[string]float64{
		"owner-1": 33.34779285360128,
		"owner-2": 36.660675099119544,
		"":        29.6427866211161,
	} {
		if got := bucket(uid, "home-index-serve"); got != want {
			t.Errorf("bucket(%q) = %v, want %v", uid, got, want)
		}
	}
}

func TestPercentParsesLikePythonFloat(t *testing.T) {
	for raw, want := range map[string]float64{
		"": 0, " 12.5 ": 12.5, "1_0": 10, "1__0": 0, "_1": 0, "0x10": 0, "inf": 100, "-inf": 0,
		"nan": 0, "250": 100, "-3": 0, "1e1": 10, ".5": 0.5, "abc": 0, " ": 0,
	} {
		if got := percent(raw); got != want {
			t.Errorf("percent(%q) = %v, want %v", raw, got, want)
		}
	}
}

func TestWriterFenceParsesAwareISOOnly(t *testing.T) {
	want := time.Date(2026, 12, 2, 5, 15, 0, 0, time.UTC)
	for raw, ok := range map[string]bool{
		"2026-12-02T05:15:00Z": true, " 2026-12-02T05:15:00+00:00 ": true, "2026-12-02 05:15:00Z": true,
		"2026-12-02T05:15Z": true, "2026-12-02T06:15:00+01:00": true, "2026-12-02T05:15:00.000Z": true,
		"2026-12-02T05:15:00": false, "2026-12-02": false, "": false, "yesterday": false,
	} {
		got, parsed := writerFence(raw)
		if parsed != ok || (ok && !got.Equal(want)) {
			t.Errorf("writerFence(%q) = %v %t, want %t", raw, got, parsed, ok)
		}
	}
}

// TestReadFactsOnEmulator reads both Firestore documents and both Redis markers for real.
// It skips without the emulator and Redis (make check provides both).
func TestReadFactsOnEmulator(t *testing.T) {
	b := docstoretest.Open(t)
	rc := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "homemode")
	ctx := t.Context()
	if _, err := b.Raw.Collection("rollout_cohorts").Doc(uid).Set(ctx, cohorts("prod", "conversations-v3-holdout", false)); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Collection("users").Doc(uid).Collection("home_list_index").Doc("cutoff").Set(ctx,
		map[string]any{"cutoff": oracleCutoff, "version": 1}); err != nil {
		t.Fatal(err)
	}
	if _, err := rc.Do(ctx, "SET", "conversations_v3:client_capable:"+uid, "1", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	if _, err := rc.Do(ctx, "SET", "episodes:client_seen:"+uid, "1", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	auto := "auto"
	r := readmodel.ListRequest{Owner: uid, Statuses: []string{"processing", "completed"}, HomeModeHeader: &auto, Now: oracleNow}
	env := map[string]string{EnvV3Stage: "all", EnvRolloutStage: "prod", EnvIndexStage: "beta", EnvIndexWriterSet: "2026-12-02T05:15:00Z"}
	var f Facts
	err := b.Store.FencedRead(ctx, live(uid), uid, func(tx *docstore.Tx) error {
		f = ReadFacts(ctx, tx, rc, r, func(k string) string { return env[k] })
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if !f.V3 || f.HeldOut || !f.Indexed || f.CutoffRead != CutoffStored || !equalTime(f.Cutoff, &oracleCutoff) {
		t.Fatalf("facts %+v", f)
	}
	if m := Resolve(r, f); m.Arm != "indexed" {
		t.Fatalf("mode %+v", m)
	}
}

type live string

func (l live) Err() error     { return nil }
func (l live) Tenant() string { return string(l) }

func equalPtr(a, b *string) bool { return (a == nil) == (b == nil) && (a == nil || *a == *b) }

func equalTime(a, b *time.Time) bool { return (a == nil) == (b == nil) && (a == nil || a.Equal(*b)) }

func deref(s *string) any {
	if s == nil {
		return nil
	}
	return *s
}
