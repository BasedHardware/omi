package rowfacts

// Cases are read from the Python oracle on origin/main (database/notifications.py
// get_cached_user_time_zone, database/cache_manager.py, utils/other/list_budget.py
// budgeted_document_get, utils/agent_capabilities/transcripts.py project and load_entries,
// database/review_store.py decode_doc). Each case is named after the lane R tap it becomes.
// gets counts read RPCs (each billed one read, found or not); Charged is the budget charge.

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const owner = "owner-synthetic-1"

func start() time.Time { return time.Date(2026, 12, 1, 9, 0, 0, 0, time.UTC) }

type fakeStore struct {
	docs  map[string]map[string]any
	err   error
	gets  int
	paths []string
}

func (s *fakeStore) get(path []string, dst any) (bool, error) {
	s.gets++
	key := strings.Join(path, "/")
	s.paths = append(s.paths, key)
	if s.err != nil {
		return false, s.err
	}
	doc, ok := s.docs[key]
	target, isMap := dst.(*map[string]any)
	if !isMap {
		return false, errors.New("fake store reads into a map only")
	}
	if ok {
		*target = doc
	}
	return ok, nil
}

func codec() crypt.Codec { return crypt.New(strings.Repeat("synthetic-secret-", 4)) }

func budget(now time.Time) *readmodel.Budget {
	return &readmodel.Budget{MaxDocuments: 25000, ReadDeadline: now.Add(24 * time.Second)}
}

func request(s *fakeStore, zones *ZoneCache, now time.Time, b *readmodel.Budget) readmodel.OwnerFacts {
	return newFacts(s.get, owner, codec(), clock.Fixed{T: now}, zones, b)
}

func zoneOf(t *testing.T, f readmodel.OwnerFacts) any {
	t.Helper()
	zone, err := f.TimeZone()
	if err != nil {
		t.Fatal(err)
	}
	if zone == nil {
		return nil
	}
	return *zone
}

func TestTimeZone(t *testing.T) {
	t.Parallel()
	withZone := map[string]map[string]any{"": {"time_zone": "America/New_York", "name": "x"}}
	cases := []struct {
		name        string
		docs        map[string]map[string]any
		warm        *string // zone cached before the request, stamped at start()
		at          time.Duration
		want        any
		gets, chrgd int
	}{
		{"rowfacts-zone-cold", withZone, nil, 0, "America/New_York", 1, 1},
		{"rowfacts-zone-warm", withZone, new("Europe/Berlin"), 599 * time.Second, "Europe/Berlin", 0, 0},
		{"rowfacts-zone-ttl-boundary", withZone, new("Europe/Berlin"), 600 * time.Second, "Europe/Berlin", 0, 0},
		{"rowfacts-zone-ttl-expired", withZone, new("Europe/Berlin"), 600*time.Second + time.Nanosecond, "America/New_York", 1, 1},
		{"rowfacts-zone-missing-field", map[string]map[string]any{"": {"name": "x"}}, nil, 0, nil, 1, 1},
		{"rowfacts-zone-empty-field", map[string]map[string]any{"": {"time_zone": ""}}, nil, 0, nil, 1, 1},
		{"rowfacts-zone-no-owner-doc", nil, nil, 0, nil, 1, 0},
		{"rowfacts-zone-missing-cached", withZone, new(""), 10 * time.Second, nil, 0, 0},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			zones := NewZoneCache(16)
			if tc.warm != nil {
				zones.set(owner, *tc.warm, start())
			}
			store := &fakeStore{docs: tc.docs}
			now := start().Add(tc.at)
			b := budget(now)
			facts := request(store, zones, now, b)
			if got := zoneOf(t, facts); got != tc.want {
				t.Fatalf("zone %v, want %v", got, tc.want)
			}
			if got := zoneOf(t, facts); got != tc.want { // memoized: no second read
				t.Fatalf("second zone %v", got)
			}
			if store.gets != tc.gets || b.Charged != tc.chrgd {
				t.Fatalf("gets %d charged %d, want %d %d", store.gets, b.Charged, tc.gets, tc.chrgd)
			}
			// The next request in the same process reads nothing: absent zones are cached too.
			next := &fakeStore{docs: tc.docs}
			if got := zoneOf(t, request(next, zones, now, nil)); got != tc.want || next.gets != 0 {
				t.Fatalf("next request zone %v gets %d", got, next.gets)
			}
		})
	}
}

// TestNonStringZoneIsUTC replays testdata/zone_vectors.json, recorded from Python's
// fallback_title: every non-string stored time_zone renders the same title as no zone.
func TestNonStringZoneIsUTC(t *testing.T) {
	t.Parallel()
	raw, err := os.ReadFile("testdata/zone_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var recorded struct {
		ControlDiffers bool `json:"control_differs"`
		Vectors        []struct {
			Name      string `json:"name"`
			Value     any    `json:"value"`
			SameAsUTC bool   `json:"same_as_utc"`
		} `json:"vectors"`
	}
	if err := json.Unmarshal(raw, &recorded); err != nil {
		t.Fatal(err)
	}
	if !recorded.ControlDiffers || len(recorded.Vectors) != 11 {
		t.Fatalf("vectors do not discriminate: %+v", recorded)
	}
	for _, vector := range recorded.Vectors {
		value := vector.Value
		if number, ok := value.(float64); ok && strings.HasPrefix(vector.Name, "int") {
			value = int64(number) // docstore decodes a Firestore integer as int64
		}
		store := &fakeStore{docs: map[string]map[string]any{"": {"time_zone": value}}}
		got := zoneOf(t, request(store, NewZoneCache(4), start(), nil))
		if !vector.SameAsUTC || got != nil {
			t.Errorf("%s: python same_as_utc=%v, go zone %v", vector.Name, vector.SameAsUTC, got)
		}
	}
}

func TestTimeZoneReadErrorIsNotCached(t *testing.T) {
	t.Parallel()
	zones := NewZoneCache(4)
	store := &fakeStore{err: errors.New("unavailable")}
	facts := request(store, zones, start(), budget(start()))
	for range 2 {
		if _, err := facts.TimeZone(); err == nil || errors.Is(err, readmodel.ErrBudgetExhausted) {
			t.Fatalf("err %v", err)
		}
	}
	if store.gets != 1 {
		t.Fatalf("gets %d", store.gets)
	}
	ok := &fakeStore{docs: map[string]map[string]any{"": {"time_zone": "Asia/Tokyo"}}}
	if got := zoneOf(t, request(ok, zones, start(), nil)); got != "Asia/Tokyo" || ok.gets != 1 {
		t.Fatalf("after error: %v gets %d", got, ok.gets)
	}
}

func TestZoneCacheEvictsLeastRecentlyUsed(t *testing.T) {
	t.Parallel()
	zones := NewZoneCache(2)
	zones.set("a", "A", start())
	zones.set("b", "B", start())
	if _, ok := zones.get("a", start()); !ok {
		t.Fatal("a missing")
	}
	zones.set("c", "C", start())
	if _, ok := zones.get("b", start()); ok {
		t.Fatal("b should be evicted")
	}
	for _, key := range []string{"a", "c"} {
		if _, ok := zones.get(key, start()); !ok {
			t.Fatalf("%s missing", key)
		}
	}
}

func TestBudget(t *testing.T) {
	t.Parallel()
	docs := map[string]map[string]any{"": {"time_zone": "UTC"}}
	cases := []struct {
		name     string
		docs     map[string]map[string]any
		b        readmodel.Budget
		gets     int
		charged  int
		exhausts bool
	}{
		{"rowfacts-budget-deadline-before-rpc", docs, readmodel.Budget{MaxDocuments: 10, ReadDeadline: start().Add(50 * time.Millisecond)}, 0, 0, true},
		{"rowfacts-budget-rpc-just-allowed", docs, readmodel.Budget{MaxDocuments: 10, ReadDeadline: start().Add(51 * time.Millisecond)}, 1, 1, false},
		{"rowfacts-budget-documents-spent", docs, readmodel.Budget{MaxDocuments: 10, Charged: 10, ReadDeadline: start().Add(time.Minute)}, 1, 11, true},
		{"rowfacts-budget-last-document", docs, readmodel.Budget{MaxDocuments: 10, Charged: 9, ReadDeadline: start().Add(time.Minute)}, 1, 10, false},
		{"rowfacts-budget-missing-doc-free", nil, readmodel.Budget{MaxDocuments: 10, Charged: 10, ReadDeadline: start().Add(time.Minute)}, 1, 10, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			store := &fakeStore{docs: tc.docs}
			b := tc.b
			_, err := request(store, NewZoneCache(4), start(), &b).TimeZone()
			if errors.Is(err, readmodel.ErrBudgetExhausted) != tc.exhausts || (err != nil && !tc.exhausts) {
				t.Fatalf("err %v", err)
			}
			if store.gets != tc.gets || b.Charged != tc.charged {
				t.Fatalf("gets %d charged %d", store.gets, b.Charged)
			}
		})
	}
}

func seal(t *testing.T, plain string) map[string]any {
	t.Helper()
	envelope, err := codec().Seal(owner, []byte(plain))
	if err != nil {
		t.Fatal(err)
	}
	return map[string]any{"review_encrypted_v1": envelope}
}

// rowsJSON is json.dumps(rows, default=_json_default) of one correction row.
const rowsJSON = `[{"segment_id": "s1", "segment_index": 0, "start": 1.5, "before": "tha", "after": "the", ` +
	`"kind": "spelling", "source": "user", "change_id": "c1", ` +
	`"created_at": {"__review_datetime__": "2026-11-30T08:00:00.250000+00:00"}, "undone": false}]`

// goStamped is what convwritestore reviewTime writes; naiveStamped a naive isoformat().
const (
	goStamped    = `[{"created_at": {"__review_datetime__": "2026-12-01T09:00:00.123456789Z"}}]`
	naiveStamped = `[{"created_at": {"__review_datetime__": "2026-12-01T09:00:00"}}]`
)

func wantRows() []any {
	return []any{map[string]any{
		"segment_id": "s1", "segment_index": int64(0), "start": 1.5, "before": "tha", "after": "the",
		"kind": "spelling", "source": "user", "change_id": "c1",
		"created_at": time.Date(2026, 11, 30, 8, 0, 0, 250000000, time.UTC), "undone": false,
	}}
}

func TestOverlay(t *testing.T) {
	t.Parallel()
	plain := []any{map[string]any{"segment_index": int64(0), "undone": true}}
	sealedRows := seal(t, rowsJSON)
	big := make([]any, maxOverlayRows+1)
	cases := []struct {
		name    string
		inline  any
		stored  map[string]any // users/{uid}/transcript_corrections/c1; nil = absent
		want    []any
		gets    int
		charged int
	}{
		{"rowfacts-overlay-inline-plain", map[string]any{"source": plain}, nil, plain, 0, 0},
		{"rowfacts-overlay-inline-encrypted", map[string]any{"source": sealedRows}, nil, wantRows(), 0, 0},
		{"rowfacts-overlay-inline-empty-dict-source", map[string]any{"source": map[string]any{}}, nil, []any{}, 0, 0},
		{"rowfacts-overlay-inline-no-source", map[string]any{"summary": "x"}, nil, nil, 0, 0},
		{"rowfacts-overlay-inline-not-a-dict", []any{}, nil, nil, 0, 0},
		{"rowfacts-overlay-inline-dict-source", map[string]any{"source": map[string]any{"a": 1}}, nil, nil, 0, 0},
		{"rowfacts-overlay-stored-encrypted", nil, map[string]any{"source": sealedRows, "fingerprint": "f"}, wantRows(), 1, 1},
		{"rowfacts-overlay-stored-plain", nil, map[string]any{"source": plain}, plain, 1, 1},
		{"rowfacts-overlay-stored-missing", nil, nil, nil, 1, 0},
		{"rowfacts-overlay-stored-not-list", nil, map[string]any{"source": map[string]any{}}, nil, 1, 1},
		{"rowfacts-overlay-stored-too-many", nil, map[string]any{"source": big}, nil, 1, 1},
		{"rowfacts-overlay-stored-corrupt-ciphertext", nil, map[string]any{"source": map[string]any{"review_encrypted_v1": "bm90IHNlYWxlZA=="}}, nil, 1, 1},
		{"rowfacts-overlay-stored-corrupt-other-field", nil, map[string]any{"source": plain, "summary": seal(t, "{not json")}, nil, 1, 1},
		{"rowfacts-overlay-stored-trailing-closer", nil, map[string]any{"source": seal(t, "[]]")}, nil, 1, 1},
		{"rowfacts-overlay-stored-corrupt-item", nil, map[string]any{"source": plain, "item": seal(t, "{")}, nil, 1, 1},
		{"rowfacts-overlay-inline-go-written-stamp", map[string]any{"source": seal(t, goStamped)}, nil, []any{map[string]any{"created_at": start().Add(123456789)}}, 0, 0},
		{"rowfacts-overlay-inline-naive-stamp", map[string]any{"source": seal(t, naiveStamped)}, nil, []any{map[string]any{"created_at": start()}}, 0, 0},
		{"rowfacts-overlay-stored-empty-envelope", nil, map[string]any{"source": map[string]any{"review_encrypted_v1": ""}}, nil, 1, 1},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			store := &fakeStore{docs: map[string]map[string]any{}}
			if tc.stored != nil {
				store.docs["transcript_corrections/c1"] = tc.stored
			}
			b := budget(start())
			facts := request(store, NewZoneCache(4), start(), b)
			for range 2 { // the second call reuses this request's read
				got, err := facts.Overlay("c1", tc.inline)
				if tc.want == nil {
					if err == nil || errors.Is(err, readmodel.ErrBudgetExhausted) {
						t.Fatalf("got %v err %v, want a swallowed error", got, err)
					}
				} else if err != nil || !same(got, tc.want) {
					t.Fatalf("got %#v err %v", got, err)
				}
			}
			if store.gets != tc.gets || b.Charged != tc.charged {
				t.Fatalf("gets %d charged %d, want %d %d", store.gets, b.Charged, tc.gets, tc.charged)
			}
		})
	}
}

func TestOverlayReadsOncePerID(t *testing.T) {
	t.Parallel()
	plain := []any{}
	store := &fakeStore{docs: map[string]map[string]any{
		"transcript_corrections/c1": {"source": plain},
		"transcript_corrections/c2": {"source": plain},
	}}
	facts := request(store, NewZoneCache(4), start(), nil)
	for _, id := range []string{"c1", "c2", "c1", "c2"} {
		if _, err := facts.Overlay(id, nil); err != nil {
			t.Fatal(err)
		}
	}
	if got := strings.Join(store.paths, ","); got != "transcript_corrections/c1,transcript_corrections/c2" {
		t.Fatalf("paths %v", store.paths)
	}
}

func TestOverlayBudgetExhaustionPropagates(t *testing.T) {
	t.Parallel()
	store := &fakeStore{docs: map[string]map[string]any{"transcript_corrections/c1": {"source": []any{}}}}
	b := &readmodel.Budget{MaxDocuments: 1, Charged: 1, ReadDeadline: start().Add(time.Minute)}
	if _, err := request(store, NewZoneCache(4), start(), b).Overlay("c1", nil); !errors.Is(err, readmodel.ErrBudgetExhausted) {
		t.Fatalf("err %v", err)
	}
}

func TestReadFailureAtDeadlineExhaustsBudget(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name     string
		err      error
		deadline time.Duration // ReadDeadline - now; now advances past it during the RPC
		exhausts bool
	}{
		{"rowfacts-budget-rpc-deadline-exceeded", context.DeadlineExceeded, time.Minute, true},
		{"rowfacts-budget-rpc-failed-past-deadline", errors.New("unavailable"), 0, true},
		{"rowfacts-budget-rpc-failed-in-time", errors.New("unavailable"), time.Minute, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			store := &fakeStore{err: tc.err}
			b := &readmodel.Budget{MaxDocuments: 10, ReadDeadline: start().Add(tc.deadline)}
			clk := &stepClock{times: []time.Time{start().Add(-time.Minute), start()}}
			_, err := newFacts(store.get, owner, codec(), clk, NewZoneCache(4), b).TimeZone()
			if err == nil || errors.Is(err, readmodel.ErrBudgetExhausted) != tc.exhausts {
				t.Fatalf("err %v", err)
			}
		})
	}
}

// stepClock returns its times in order, then repeats the last.
type stepClock struct{ times []time.Time }

func (c *stepClock) Now() time.Time {
	now := c.times[0]
	if len(c.times) > 1 {
		c.times = c.times[1:]
	}
	return now
}

func (c *stepClock) After(time.Duration) <-chan time.Time { return nil }

func TestSuggestableVoicesLeftToVoicefacts(t *testing.T) {
	t.Parallel()
	if request(&fakeStore{}, NewZoneCache(1), start(), nil).SuggestableVoices != nil {
		t.Fatal("SuggestableVoices must stay nil")
	}
}

// same compares decoded values by their Go syntax; fmt prints map keys sorted.
func same(a, b any) bool { return fmt.Sprintf("%#v", a) == fmt.Sprintf("%#v", b) }
