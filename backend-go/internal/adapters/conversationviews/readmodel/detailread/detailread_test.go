package detailread

import (
	"bytes"
	"encoding/base64"
	"encoding/json"
	"errors"
	"maps"
	"math"
	"os"
	"sort"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// oracle is testdata/oracle.json, written by testdata/oracle.py from Python's own functions.
// Its cases stand in for lane R's detailread taps and carry the names those taps will have.
type oracle struct {
	Secret string `json:"secret"`
	Owner  string `json:"owner"`
	Detail []struct {
		Name  string `json:"name"`
		Given struct {
			Rows         []map[string]any `json:"rows"`
			Tombstones   []string         `json:"tombstones"`
			Photos       map[string][]any `json:"photos"`
			Subscription string           `json:"subscription"`
		} `json:"given"`
		Query struct {
			ID     string  `json:"id"`
			Source *string `json:"source"`
		} `json:"query"`
		Then map[string]any `json:"then"`
	} `json:"detail"`
	Finish []struct {
		Name      string         `json:"name"`
		Row       map[string]any `json:"row"`
		LiveRecap bool           `json:"live_recap"`
		Then      map[string]any `json:"then"`
	} `json:"finish"`
	Notes []struct {
		Name string         `json:"name"`
		Row  map[string]any `json:"row"`
		Then map[string]any `json:"then"`
	} `json:"notes"`
	Order []struct {
		Name         string         `json:"name"`
		Row          map[string]any `json:"row"`
		HoldIn       map[string]any `json:"hold_in"`
		HoldOut      map[string]any `json:"hold_out"`
		Then         map[string]any `json:"then"`
		Diverges     string         `json:"diverges"`
		SingleBefore map[string]any `json:"single_before"`
		SingleAfter  map[string]any `json:"single_after"`
	} `json:"order"`
	Cohort []struct {
		Name   string `json:"name"`
		Owner  string `json:"owner"`
		Cohort string `json:"cohort"`
		Then   bool   `json:"then"`
	} `json:"cohort"`
	Dumps []struct {
		Name  string `json:"name"`
		Value any    `json:"value"`
		Then  string `json:"then"`
	} `json:"dumps"`
}

func loadOracle(t *testing.T) oracle {
	t.Helper()
	raw, err := os.ReadFile("testdata/oracle.json")
	if err != nil {
		t.Fatal(err)
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var o oracle
	if err := decoder.Decode(&o); err != nil {
		t.Fatal(err)
	}
	return o
}

// value turns the fixture's JSON into what docstore decodes: {"$t"} is a time, {"$b"} bytes,
// a number with a fraction or exponent a float64, else an int64.
func value(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case json.Number:
		return pyNumbers(x)
	case []any:
		out := make([]any, len(x))
		for i := range x {
			out[i] = value(t, x[i])
		}
		return out
	case map[string]any:
		if stamp, ok := x["$t"].(string); ok && len(x) == 1 {
			parsed, err := time.Parse(time.RFC3339Nano, stamp)
			if err != nil {
				t.Fatal(err)
			}
			return parsed
		}
		if encoded, ok := x["$b"].(string); ok && len(x) == 1 {
			decoded, err := base64.StdEncoding.DecodeString(encoded)
			if err != nil {
				t.Fatal(err)
			}
			return decoded
		}
		out := make(map[string]any, len(x))
		for k := range x {
			out[k] = value(t, x[k])
		}
		return out
	default:
		return v
	}
}

func fields(t *testing.T, m map[string]any) map[string]any {
	t.Helper()
	return asMap(value(t, m))
}

type fakeSource struct {
	rows       map[string]map[string]any
	tombstones map[string]bool
	photos     map[string][]any
	paid       string
	photoReads int
	subNow     time.Time
	tombReads  int
	tombErr    error
}

func (f *fakeSource) Window(readmodel.Query, func(readmodel.Stored) (bool, error)) error {
	return errors.New("not used")
}

func (f *fakeSource) Hydrate([]string, []string) (map[string]readmodel.Stored, error) {
	return nil, errors.New("not used")
}

func (f *fakeSource) Get(id string) (readmodel.Stored, bool, error) {
	row, ok := f.rows[id]
	if !ok {
		return readmodel.Stored{}, false, nil
	}
	copied := make(map[string]any, len(row))
	maps.Copy(copied, row)
	return readmodel.Stored{ID: id, Fields: copied}, true, nil
}

func (f *fakeSource) Photos(id string) ([]any, error) {
	f.photoReads++
	return f.photos[id], nil
}

func (f *fakeSource) Subscription(now time.Time) (active, paid bool, err error) {
	f.subNow = now
	switch f.paid {
	case "paid":
		return true, true, nil
	case "error":
		return false, false, errors.New("subscription unavailable")
	default:
		return false, false, nil
	}
}

func (f *fakeSource) Tombstoned(id string) (bool, error) {
	f.tombReads++
	return f.tombstones[id], f.tombErr
}

// testNow is the request clock the tests pass; Python's subscription check is replaced in the
// oracle, so its value only has to reach Subscription.
func testNow() time.Time { return time.Date(2026, 12, 1, 10, 30, 0, 0, time.UTC) }

// noBlobAbsent: every synthetic oracle row prepares (inline transcripts).
func allAllowed(map[string]any) (bool, error) { return true, nil }

func noBlobAbsent(readmodel.Stored) bool { return false }

// TestResolveMatchesPython replays get_conversation_by_id's answers: Resolve, then the source
// check, over the same stored documents. The synthetic rows are visible and prepare to
// themselves on the fields compared, so the steps in between (C2, C4) cannot change the answer.
func TestResolveMatchesPython(t *testing.T) {
	o := loadOracle(t)
	if len(o.Detail) < 20 {
		t.Fatalf("detail cases = %d, want >= 20", len(o.Detail))
	}
	for _, c := range o.Detail {
		t.Run(c.Name, func(t *testing.T) {
			src := &fakeSource{rows: map[string]map[string]any{}, tombstones: map[string]bool{}, photos: map[string][]any{}, paid: c.Given.Subscription}
			for _, raw := range c.Given.Rows {
				row := fields(t, raw)
				doc := asString(row["$doc"])
				if doc == "" {
					doc = asString(row["id"])
				}
				delete(row, "$doc")
				src.rows[doc] = row
			}
			for _, id := range c.Given.Tombstones {
				src.tombstones[id] = true
			}
			for id, photos := range c.Given.Photos {
				src.photos[id] = asList(value(t, photos))
			}
			q := readmodel.DetailQuery{ID: c.Query.ID, Source: c.Query.Source}
			got := detailAnswer(src, o.Owner, q)
			want := fields(t, c.Then)
			if !equal(got, want) {
				t.Fatalf("got %#v, want %#v", got, want)
			}
		})
	}
}

func detailAnswer(src *fakeSource, owner string, q readmodel.DetailQuery) map[string]any {
	stored, err := Resolve(src, owner, q, testNow(), noBlobAbsent, allAllowed)
	if err == nil {
		err = CheckSource(readmodel.Row(stored.Fields), q)
	}
	if refusal, ok := errors.AsType[RefusalError](err); ok {
		return map[string]any{"status": int64(refusal.Status), "detail": refusal.Detail}
	}
	if err != nil {
		return map[string]any{"error": err.Error()}
	}
	return map[string]any{
		"status": int64(200), "id": stored.Fields["id"], "source": stored.Fields["source"], "photos": stored.Fields["photos"],
	}
}

// TestFinishMatchesPython replays the live-summary block and present_generated_note_sections
// on rows the hold projection leaves unchanged.
func TestFinishMatchesPython(t *testing.T) {
	o := loadOracle(t)
	codec := crypt.New(o.Secret)
	for _, c := range o.Finish {
		t.Run(c.Name, func(t *testing.T) {
			got := PresentNoteSections(LiveSummary(fields(t, c.Row), codec, o.Owner, c.LiveRecap))
			if want := fields(t, c.Then); !equal(map[string]any(got), want) {
				t.Fatalf("got %#v\nwant %#v", got, want)
			}
		})
	}
	for _, c := range o.Notes {
		t.Run(c.Name, func(t *testing.T) {
			got := PresentNoteSections(LiveSummary(fields(t, c.Row), codec, o.Owner, false))
			if want := fields(t, c.Then); !equal(map[string]any(got), want) {
				t.Fatalf("got %#v\nwant %#v", got["structured"], want["structured"])
			}
		})
	}
}

// detailTail is the order the integration runs after visibility: LiveSummary, then the hold
// projection (homeproject.DetailHold, a sibling this package may not import), then
// PresentNoteSections.
func detailTail(r readmodel.Row, c crypt.Codec, owner string, hold func(readmodel.Row) readmodel.Row) readmodel.Row {
	return PresentNoteSections(hold(LiveSummary(r, c, owner, false)))
}

// TestOrderMatchesPython runs the full order on the two rows where any single position for
// the old Finish diverged. The hold step replays Python's own transcribing_hold.project and
// historical_projection.project, after checking that LiveSummary handed it Python's input.
func TestOrderMatchesPython(t *testing.T) {
	o := loadOracle(t)
	if len(o.Order) != 2 {
		t.Fatalf("order cases = %d, want 2", len(o.Order))
	}
	for _, c := range o.Order {
		t.Run(c.Name, func(t *testing.T) {
			holdIn, holdOut := fields(t, c.HoldIn), fields(t, c.HoldOut)
			hold := func(r readmodel.Row) readmodel.Row {
				if !equal(map[string]any(r), holdIn) {
					t.Fatalf("hold input %#v\nwant %#v", r, holdIn)
				}
				return holdOut
			}
			got := detailTail(fields(t, c.Row), crypt.New(o.Secret), o.Owner, hold)
			want := fields(t, c.Then)
			if !equal(map[string]any(got), want) {
				t.Fatalf("got %#v\nwant %#v", got, want)
			}
			single := map[string]map[string]any{"single_before": c.SingleBefore, "single_after": c.SingleAfter}[c.Diverges]
			if equal(want, fields(t, single)) {
				t.Fatalf("Python's %s order equals its full order: the case no longer tells them apart", c.Diverges)
			}
		})
	}
}

func TestLiveRecapMatchesPython(t *testing.T) {
	for _, c := range loadOracle(t).Cohort {
		if got := LiveRecap(c.Owner, c.Cohort); got != c.Then {
			t.Errorf("%s: got %v, want %v", c.Name, got, c.Then)
		}
	}
}

func TestDumpsMatchesPython(t *testing.T) {
	for _, c := range loadOracle(t).Dumps {
		var b strings.Builder
		if !pyDumps(&b, value(t, c.Value)) || b.String() != c.Then {
			t.Errorf("%s:\n got %s\nwant %s", c.Name, b.String(), c.Then)
		}
	}
}

// TestResolveBlobAbsent is read from routers/conversations.py:312-316 and
// sync_conversation_snapshot.read_redirected: Python prepares the requested row, and a bridge's
// survivor, before any other check, so a row whose preparation reads as None is 404 before the
// bridge, recording and lock checks. Lane R records these with C1's row_absent outcome.
func TestResolveBlobAbsent(t *testing.T) {
	rows := map[string]map[string]any{
		"locked":   {"id": "locked", "is_locked": true, "absent": true, "has_photos": false},
		"donor":    {"id": "donor", "deleted": true, "sync_merged_into": "live", "absent": true},
		"donor2":   {"id": "donor2", "deleted": true, "sync_merged_into": "gone"},
		"gone":     {"id": "gone", "absent": true},
		"live":     {"id": "live", "has_photos": false},
		"paidlock": {"id": "paidlock", "is_locked": true, "has_photos": false},
	}
	absent := func(s readmodel.Stored) bool { return s.Fields["absent"] == true }
	cases := []struct {
		id         string
		paid       string
		wantStatus int
		wantTombs  int
	}{
		{"locked", "paid", 404, 0},
		{"donor", "", 404, 0},
		{"donor2", "", 404, 2},
		{"paidlock", "paid", 503, 1},
	}
	for _, c := range cases {
		src := &fakeSource{rows: rows, paid: c.paid}
		_, err := Resolve(src, "u", readmodel.DetailQuery{ID: c.id}, testNow(), absent, allAllowed)
		refusal, ok := errors.AsType[RefusalError](err)
		if !ok || refusal.Status != c.wantStatus || src.tombReads != c.wantTombs {
			t.Errorf("%s: err %v, tombstone reads %d; want %d and %d", c.id, err, src.tombReads, c.wantStatus, c.wantTombs)
		}
		if c.id == "paidlock" && !src.subNow.Equal(testNow()) {
			t.Errorf("Subscription got now %v, want %v", src.subNow, testNow())
		}
	}
	src := &fakeSource{rows: rows}
	if stored, err := Resolve(src, "u", readmodel.DetailQuery{ID: "live"}, testNow(), absent, allAllowed); err != nil || stored.ID != "live" || src.photoReads != 0 {
		t.Fatalf("live: %v %v, photo reads %d (has_photos false reads none)", stored.ID, err, src.photoReads)
	}
}

// A deletion marker hides a row that outlived it, before its lock or photos are read, and a
// marker that cannot be read never lets the row through.
func TestResolveHidesAMarkedRow(t *testing.T) {
	rows := map[string]map[string]any{"live": {"id": "live"}, "locked": {"id": "locked", "is_locked": true}, "other": {"id": "live"}}
	for _, id := range []string{"live", "locked", "other"} {
		src := &fakeSource{rows: rows, tombstones: map[string]bool{"live": true, "locked": true}}
		_, err := Resolve(src, "u", readmodel.DetailQuery{ID: id}, testNow(), noBlobAbsent, allAllowed)
		if refusal, ok := errors.AsType[RefusalError](err); !ok || refusal.Status != 404 || src.photoReads != 0 || !src.subNow.IsZero() {
			t.Errorf("%s: %v, photo reads %d, subscription read at %v", id, err, src.photoReads, src.subNow)
		}
	}
	src := &fakeSource{rows: rows, tombErr: readmodel.ErrMarkerUnread}
	if row, err := Resolve(src, "u", readmodel.DetailQuery{ID: "live"}, testNow(), noBlobAbsent, allAllowed); !errors.Is(err, readmodel.ErrMarkerUnread) || row.Fields != nil {
		t.Errorf("unread marker: %v %v", row, err)
	}
}

// TestOwesEnrichment is read from get_conversation_by_id's may_enrich branch (a write Go never
// makes); lane R records no tap for it, because Go must not serve those rows.
func TestOwesEnrichment(t *testing.T) {
	cases := []struct {
		name string
		row  readmodel.Row
		poll bool
		want bool
	}{
		{"deferred", readmodel.Row{"deferred": true}, false, true},
		{"deferred status poll", readmodel.Row{"deferred": true}, true, false},
		{"deferred idle backlog", readmodel.Row{"deferred": true, "idle_backlog": true}, false, false},
		{"deferred processing deferred", readmodel.Row{"deferred": true, "processing_deferred": true}, false, false},
		{"not deferred", readmodel.Row{"deferred": false}, false, false},
	}
	for _, c := range cases {
		if got := OwesEnrichment(c.row, readmodel.DetailQuery{StatusPoll: c.poll}); got != c.want {
			t.Errorf("%s: got %v, want %v", c.name, got, c.want)
		}
	}
}

func equal(a, b any) bool {
	switch x := a.(type) {
	case map[string]any:
		y, ok := b.(map[string]any)
		return ok && equalMaps(x, y)
	case readmodel.Row:
		return equal(map[string]any(x), b)
	case []any:
		y, ok := b.([]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for i := range x {
			if !equal(x[i], y[i]) {
				return false
			}
		}
		return true
	case time.Time:
		y, ok := b.(time.Time)
		return ok && x.Equal(y)
	case float64:
		y, ok := b.(float64)
		return ok && (x == y || math.IsNaN(x) && math.IsNaN(y))
	default:
		return a == b
	}
}

func equalMaps(x, y map[string]any) bool {
	if len(x) != len(y) {
		return false
	}
	keys := make([]string, 0, len(x))
	for k := range x {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	for _, k := range keys {
		v, ok := y[k]
		if !ok || !equal(x[k], v) {
			return false
		}
	}
	return true
}
