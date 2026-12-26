package homemode

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"
	"strings"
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
		r.Sources, r.SourcesSent = splitList(*p.Sources), *p.Sources != ""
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

// lookup is os.LookupEnv over a map; "<absent>" (the oracle's marker) is unset.
func lookup(env map[string]string) func(string) (string, bool) {
	return func(key string) (string, bool) {
		v, ok := env[key]
		return v, ok && v != "<absent>"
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
			env := lookup(map[string]string{
				EnvV3Stage: "all", EnvRolloutStage: "prod", EnvIndexStage: "beta",
				EnvIndexWriterSet: "2026-12-02T05:15:00Z",
			})
			getenv := func(key string) (string, bool) {
				if mark, ok := marks[key]; ok {
					asked = append(asked, mark)
				}
				return env(key)
			}
			rd := reads{
				exists: func(key string) (bool, error) {
					switch key {
					case "conversations_v3:client_capable:owner-1":
						return c.V3, nil
					case "episodes:client_seen:owner-1":
						return c.Indexed, nil
					}
					t.Fatalf("unexpected key %q", key)
					return false, nil
				},
				cohorts: func() (map[string]any, bool, error) {
					return cohorts("prod", "conversations-v3-holdout", c.Held), true, nil
				},
				cutoff: func() (map[string]any, bool, error) {
					if c.Cutoff != "stored" {
						return nil, false, nil
					}
					return map[string]any{"cutoff": oracleCutoff, "version": int64(1)}, true, nil
				},
			}
			r := c.request()
			f := readFacts(r, getenv, newCaches(10, 10, 10), rd)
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
	r := homeRequest(oracleNow)
	env := lookup(map[string]string{EnvV3Stage: "all", EnvIndexOwners: "owner-1", EnvIndexWriterSet: "2026-12-02T05:15:00Z"})
	rd := reads{
		exists:  func(string) (bool, error) { return true, nil },
		cohorts: func() (map[string]any, bool, error) { return nil, false, nil },
		cutoff:  func() (map[string]any, bool, error) { return nil, false, nil },
	}
	f := readFacts(r, env, newCaches(10, 10, 10), rd)
	if f.CutoffRead != CutoffMissing || f.Cutoff != nil || !f.Indexed {
		t.Fatalf("facts %+v", f)
	}
	m := Resolve(r, f)
	if m.Arm != "legacy" || !m.Echo || m.Restart || !m.V3Home {
		t.Fatalf("mode %+v", m)
	}
}

func homeRequest(now time.Time) readmodel.ListRequest {
	auto := "auto"
	return readmodel.ListRequest{Owner: "owner-1", Limit: 50, Statuses: []string{"processing", "completed"},
		HomeModeHeader: &auto, Now: now}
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
			o := newOwner(lookup(map[string]string{EnvIndexWriterSet: tc.fence}), readsCutoff(func() (map[string]any, bool, error) {
				reads++
				return tc.fields, tc.found, tc.err
			}))
			o.now = tc.now
			got, out := o.cutoff()
			if out != tc.out || reads != tc.reads || !equalTime(got, tc.want) {
				t.Fatalf("cutoff %v %q after %d reads, want %v %q after %d", got, out, reads, tc.want, tc.out, tc.reads)
			}
		})
	}
}

func readsCutoff(fn func() (map[string]any, bool, error)) reads { return reads{cutoff: fn} }

func cohorts(env, name string, member bool) map[string]any {
	return map[string]any{"cohorts": map[string]any{env: map[string]any{name: member}}}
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

// TestReadFactsOnEmulator reads both Firestore documents and both Redis markers for real, in
// the request's one fenced read: the deletion marker is read first and once, and the facts and
// the page share its snapshot. It skips without the emulator and Redis (make check provides both).
func TestReadFactsOnEmulator(t *testing.T) {
	b := docstoretest.Open(t)
	store, reads := meteredReads(t, b)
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
	r := homeRequest(oracleNow)
	r.Owner = uid
	env := lookup(map[string]string{EnvV3Stage: "all", EnvRolloutStage: "prod", EnvIndexStage: "beta", EnvIndexWriterSet: "2026-12-02T05:15:00Z"})
	var f Facts
	*reads = nil
	err := store.ReadTenant(ctx, live(uid), func(tx docstore.TenantReadTx) error {
		f = ReadFacts(ctx, tx, RedisExists(rc), newCaches(10, 10, 10), r, env)
		var row map[string]any
		_, err := tx.Get([]string{"conversations", "c1"}, &row) // the page's reads, same snapshot
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	// Accounting names rollout_cohorts/{owner} and the cutoff document "other".
	if want := []string{docstore.MarkerCollection, "other", "other", "users/conversations"}; !slices.Equal(*reads, want) {
		t.Fatalf("reads in order %v, want %v: the marker first and once, then the facts and the page", *reads, want)
	}
	if !f.V3 || f.HeldOut || !f.Indexed || f.CutoffRead != CutoffStored || !equalTime(f.Cutoff, &oracleCutoff) || len(f.Faults) > 0 {
		t.Fatalf("facts %+v", f)
	}
	if m := Resolve(r, f); m.Arm != "indexed" {
		t.Fatalf("mode %+v", m)
	}
}

// meteredReads is a store on b's emulator project that records each billed read's collection,
// in order.
func meteredReads(t *testing.T, b docstoretest.Bench) (*docstore.Store, *[]string) {
	t.Helper()
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "") // the client then dials Config.Emulator, through the accounting
	project := strings.Split(b.Raw.Doc("users/owner").Path, "/")[1]
	reads := new([]string)
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, _, _ string, n int) {
			for range n {
				*reads = append(*reads, collection)
			}
		},
		Write: func(string, string, string) { t.Error("ReadFacts wrote to Firestore") },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := store.Close(); err != nil {
			t.Error(err)
		}
	})
	return store, reads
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
