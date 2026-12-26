package homemode

import (
	"errors"
	"maps"
	"slices"
	"testing"
	"time"
)

// store is a fake of the three stores whose values the test changes, counting reads.
type store struct {
	seen, capable, held  bool
	markerErr, cohortErr error
	cutoff               *time.Time
	cutoffErr            error
	count                map[string]int
}

func (s *store) reads() reads {
	s.count = map[string]int{}
	return reads{
		exists: func(key string) (bool, error) {
			name := map[string]string{"episodes:client_seen:owner-1": "seen", "conversations_v3:client_capable:owner-1": "capable"}[key]
			s.count[name]++
			return map[string]bool{"seen": s.seen, "capable": s.capable}[name] && s.markerErr == nil, s.markerErr
		},
		cohorts: func() (map[string]any, bool, error) {
			s.count["cohorts"]++
			return cohorts("prod", "conversations-v3-holdout", s.held), true, s.cohortErr
		},
		cutoff: func() (map[string]any, bool, error) {
			s.count["cutoff"]++
			if s.cutoff == nil {
				return nil, false, s.cutoffErr
			}
			return map[string]any{"cutoff": *s.cutoff}, true, s.cutoffErr
		},
	}
}

// cachedEnv is a beta-stage v3 owner admitted to the index through the beta marker, so one
// Home request asks every cached store once.
var cachedEnv = lookup(map[string]string{
	EnvV3Stage: "beta", EnvRolloutStage: "prod", EnvIndexStage: "beta", EnvIndexWriterSet: "2026-12-02T05:15:00Z",
})

// TestCachesBillWhatPythonBills: N Home requests for one owner inside every TTL read each
// store once, as one Python process does (markers 120 s, membership 60 s, cutoff kept).
func TestCachesBillWhatPythonBills(t *testing.T) {
	s := &store{seen: true, capable: true, cutoff: &oracleCutoff}
	rd, c := s.reads(), newCaches(10, 10, 10)
	for i := range 6 {
		f := readFacts(homeRequest(oracleNow.Add(time.Duration(i)*10*time.Second)), cachedEnv, c, rd)
		want := CutoffStored
		if i > 0 {
			want = CutoffCached
		}
		if !f.V3 || f.HeldOut || !f.Indexed || f.CutoffRead != want || len(f.Faults) > 0 {
			t.Fatalf("request %d: facts %+v", i, f)
		}
	}
	if want := map[string]int{"seen": 1, "capable": 1, "cohorts": 1, "cutoff": 1}; !maps.Equal(s.count, want) {
		t.Fatalf("reads %v, want %v", s.count, want)
	}
}

// TestCachesSeeChangesAfterTheTTL: a changed value is seen once its TTL has passed and not
// before, as in Python. A stored cutoff is never re-read; a missing one after 600 s.
func TestCachesSeeChangesAfterTheTTL(t *testing.T) {
	s := &store{seen: true, capable: true}
	rd, c := s.reads(), newCaches(10, 10, 10)
	at := func(d time.Duration) Facts { return readFacts(homeRequest(oracleNow.Add(d)), cachedEnv, c, rd) }
	if f := at(0); !f.V3 || f.HeldOut || f.CutoffRead != CutoffMissing {
		t.Fatalf("t0 facts %+v", f)
	}
	s.held, s.capable, s.cutoff = true, false, &oracleCutoff
	if f := at(59*time.Second + 999*time.Millisecond); !f.V3 || f.HeldOut || f.CutoffRead != CutoffMissing {
		t.Fatalf("a change seen before its TTL: %+v", f)
	}
	if f := at(60 * time.Second); !f.HeldOut {
		t.Fatal("holdout not seen at the 60 s membership TTL")
	}
	if f := at(119 * time.Second); !f.V3 {
		t.Fatal("capability refreshed before the 120 s marker TTL")
	}
	if f := at(120 * time.Second); f.V3 {
		t.Fatal("capability not refreshed at the 120 s marker TTL")
	}
	s.held, s.capable = false, true
	if f := at(300 * time.Second); !f.V3 || f.HeldOut || f.CutoffRead != CutoffMissing {
		t.Fatalf("missing cutoff re-read before 600 s: %+v", f)
	}
	if f := at(600 * time.Second); f.CutoffRead != CutoffStored || !equalTime(f.Cutoff, &oracleCutoff) {
		t.Fatalf("cutoff not read at 600 s: %+v", f)
	}
	later := oracleCutoff.Add(time.Hour)
	s.cutoff = &later
	if f := at(48 * time.Hour); f.CutoffRead != CutoffCached || !equalTime(f.Cutoff, &oracleCutoff) {
		t.Fatalf("a stored cutoff is kept for the process, as in Python: %+v", f)
	}
}

// TestFailedReadsCacheOnlyWherePythonDoes: a failed cutoff read is retried on the next request;
// a failed marker read (cached as absent, 120 s) and a failed membership read (unknown, 60 s)
// are not, as in Python. Each read fault is reported once; the holdout fallback per request.
func TestFailedReadsCacheOnlyWherePythonDoes(t *testing.T) {
	s := &store{seen: true, capable: true, cutoffErr: errors.New("unavailable")}
	rd, c := s.reads(), newCaches(10, 10, 10)
	env := lookup(map[string]string{EnvV3Stage: "all", EnvRolloutStage: "prod", EnvIndexOwners: "owner-1",
		EnvIndexWriterSet: "2026-12-02T05:15:00Z"})
	for i := range 2 {
		if f := readFacts(homeRequest(oracleNow.Add(time.Duration(i)*time.Second)), env, c, rd); f.CutoffRead != CutoffError {
			t.Fatalf("request %d: %+v", i, f)
		}
	}
	if s.count["cutoff"] != 2 {
		t.Fatalf("cutoff read %d times, want 2 (a failure is not cached)", s.count["cutoff"])
	}

	s = &store{markerErr: errors.New("down"), cohortErr: errors.New("timeout")}
	rd, c = s.reads(), newCaches(10, 10, 10)
	first := readFacts(homeRequest(oracleNow), cachedEnv, c, rd)
	second := readFacts(homeRequest(oracleNow.Add(30*time.Second)), cachedEnv, c, rd)
	if first.V3 || second.V3 {
		t.Fatal("a marker or membership fault admitted v3")
	}
	if want := []Fault{FaultMarkerRead, FaultCohortRead}; !slices.Equal(first.Faults, want) || len(second.Faults) > 0 {
		t.Fatalf("faults %v then %v, want %v then none", first.Faults, second.Faults, want)
	}
	if want := map[string]int{"seen": 1, "cohorts": 1}; !maps.Equal(s.count, want) {
		t.Fatalf("reads %v, want %v (failures cached as Python caches them)", s.count, want)
	}

	s = &store{capable: true, cohortErr: errors.New("timeout")}
	rd, c = s.reads(), newCaches(10, 10, 10)
	all := lookup(map[string]string{EnvV3Stage: "all", EnvRolloutStage: "prod"})
	for i := range 2 {
		f := readFacts(homeRequest(oracleNow.Add(time.Duration(i)*time.Second)), all, c, rd)
		want := []Fault{FaultHoldoutUnknown}
		if i == 0 {
			want = []Fault{FaultCohortRead, FaultHoldoutUnknown}
		}
		if !f.V3 || f.HeldOut || !slices.Equal(f.Faults, want) {
			t.Fatalf("request %d: %+v, want faults %v", i, f, want)
		}
	}
}

func TestCachesAreBounded(t *testing.T) {
	c := newTTLCache[bool](2, false)
	for _, k := range []string{"a", "b", "c"} {
		c.put(k, true, time.Time{})
	}
	if len(c.entries) > 2 {
		t.Fatalf("%d entries, bound 2", len(c.entries))
	}
	if _, hit := c.get("c", oracleNow); !hit {
		t.Fatal("the newest entry was dropped")
	}
}

// Stored cutoffs and membership evict the least recently used owner, as Python's OrderedDict
// memos do (home_visibility_index._Cutoffs, rollout_cohorts._TTLReads): a read keeps an owner.
func TestLRUCachesEvictTheOldest(t *testing.T) {
	c := newTTLCache[bool](2, true)
	c.put("a", true, time.Time{})
	c.put("b", true, time.Time{})
	if _, hit := c.get("a", oracleNow); !hit {
		t.Fatal("a missing")
	}
	c.put("c", true, time.Time{})
	for key, want := range map[string]bool{"a": true, "b": false, "c": true} {
		if _, hit := c.get(key, oracleNow); hit != want {
			t.Errorf("%s: hit %v, want %v", key, hit, want)
		}
	}
	if len(c.entries) != 2 || c.order.Len() != 2 {
		t.Fatalf("%d entries, %d ordered", len(c.entries), c.order.Len())
	}
	if p := NewCaches(); p.seen.size != 50_000 || p.cutoffs.size != 50_000 || !p.cutoffs.lru || p.members.size != 4096 || !p.members.lru || p.seen.lru {
		t.Fatalf("Python's bounds: %+v", p)
	}
}
