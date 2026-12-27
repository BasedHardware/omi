package disclosure

import (
	"bytes"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

const owner = "synthetic-uid-1"

// oracleCase is one card and what Python's own functions answered for it (testdata/oracle.py).
type oracleCase struct {
	Store   map[string]map[string]any `json:"store"`
	Card    map[string]any            `json:"card"`
	Allowed bool                      `json:"allowed"`
	Then    *struct {
		Whole bool           `json:"whole"`
		Card  map[string]any `json:"card"`
	} `json:"then"`
}

func loadCases(t *testing.T) []oracleCase {
	t.Helper()
	raw, err := os.ReadFile("testdata/oracle.json")
	if err != nil {
		t.Fatal(err)
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var cases []oracleCase
	if err := decoder.Decode(&cases); err != nil || len(cases) == 0 {
		t.Fatalf("%d cases, %v", len(cases), err)
	}
	for i := range cases {
		cases[i].Card = stored(t, cases[i].Card)
		for path, fields := range cases[i].Store {
			cases[i].Store[path] = stored(t, fields)
		}
		if then := cases[i].Then; then != nil {
			then.Card = stored(t, then.Card)
		}
	}
	return cases
}

func stored(t *testing.T, fields map[string]any) map[string]any {
	t.Helper()
	return as[map[string]any](decoded(t, fields))
}

// decoded turns the fixture's JSON into what docstore decodes.
func decoded(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case json.Number:
		if n, err := x.Int64(); err == nil && !strings.ContainsAny(x.String(), ".eE") {
			return n
		}
		f, err := x.Float64()
		if err != nil {
			t.Fatal(err)
		}
		return f
	case []any:
		for i := range x {
			x[i] = decoded(t, x[i])
		}
	case map[string]any:
		if stamp, ok := x["$t"].(string); ok {
			at, err := time.Parse(time.RFC3339Nano, stamp)
			if err != nil {
				t.Fatal(err)
			}
			return at.UTC()
		}
		for key := range x {
			x[key] = decoded(t, x[key])
		}
	}
	return v
}

// memory is the owner's documents, with each read counted; read number fail does not answer.
type memory struct {
	docs        map[string]map[string]any
	reads, fail int
	err         error
}

func (m *memory) next() error {
	if m.reads++; m.reads == m.fail {
		return m.err
	}
	return nil
}

func (m *memory) Get(path []string, dst any) (bool, error) {
	if err := m.next(); err != nil {
		return false, err
	}
	fields, ok := m.docs[strings.Join(path, "/")]
	if out, isMap := dst.(*map[string]any); isMap && ok {
		*out = fields
	}
	return ok, nil
}

func (m *memory) GetMany(collection string, ids []string) ([]docstore.Snapshot, error) {
	if collection != "deleted_conversations" {
		return nil, errors.New("a recording read without its mask")
	}
	return m.GetMasked(collection, ids, nil)
}

func (m *memory) GetMasked(collection string, ids, fields []string) ([]docstore.Snapshot, error) {
	if err := m.next(); err != nil {
		return nil, err
	}
	out := make([]docstore.Snapshot, len(ids))
	for i, id := range ids {
		doc, ok := m.docs[collection+"/"+id]
		if !ok {
			continue
		}
		out[i] = docstore.Snapshot{Exists: true, Fields: map[string]any{}}
		for _, name := range fields {
			if v, set := doc[name]; set {
				out[i].Fields[name] = v
			}
		}
	}
	return out, nil
}

// TestPythonAnswers holds Go to what Python's project_card and pairing_allows answer for the same
// stored data: the card itself, the same reduced card, or nothing.
func TestPythonAnswers(t *testing.T) {
	kinds := map[string]int{}
	for i, c := range loadCases(t) {
		cards := New(&memory{docs: c.Store}, owner)
		if allowed, err := cards.Allowed(c.Card); err != nil || allowed != c.Allowed {
			t.Errorf("case %d: allowed %v, %v; Python %v", i, allowed, err, c.Allowed)
		}
		card, reduced, err := New(&memory{docs: c.Store}, owner).Project(c.Card)
		switch {
		case c.Then == nil:
			kinds["hidden"]++
			if !errors.Is(err, ErrHidden) || card != nil {
				t.Errorf("case %d: Python hides the card; Go answers %v, %v", i, card, err)
			}
		case c.Then.Whole:
			kinds["whole"]++
			if err != nil || reduced || !readmodeltest.Same(map[string]any(card), c.Card) {
				t.Errorf("case %d: Python serves the stored card; Go answers reduced=%v, %v", i, reduced, err)
			}
		default:
			kinds["reduced"]++
			if err != nil || !reduced || !readmodeltest.Same(map[string]any(card), c.Then.Card) {
				t.Errorf("case %d:\n  Python %v\n  Go     %v, %v", i, c.Then.Card, card, err)
			}
		}
	}
	t.Logf("%v", kinds)
	if kinds["hidden"] < 20 || kinds["whole"] < 20 || kinds["reduced"] < 20 {
		t.Errorf("the cases do not cover every answer: %v", kinds)
	}
}

// TestUnreadIsNeverShown fails each read a card needs, one at a time: the answer is always
// ErrUnread, never the card and never Python's 404, which a phone takes as a deleted conversation.
func TestUnreadIsNeverShown(t *testing.T) {
	failed := 0
	for i, c := range loadCases(t) {
		counted := &memory{docs: c.Store}
		_, _, want := New(counted, owner).Project(c.Card)
		if want != nil && !errors.Is(want, ErrHidden) {
			t.Fatal(want)
		}
		for n := 1; n <= counted.reads; n++ {
			card, _, err := New(&memory{docs: c.Store, fail: n, err: errors.New("firestore unavailable")}, owner).Project(c.Card)
			if !errors.Is(err, ErrUnread) || card != nil {
				t.Errorf("case %d, read %d of %d failed: %v, %v", i, n, counted.reads, card, err)
			}
			failed++
		}
	}
	if failed < 200 {
		t.Errorf("only %d failed reads", failed)
	}
}

// TestUnaddressableRecording is an id Firestore cannot look up: Python's rejected read is its 404.
func TestUnaddressableRecording(t *testing.T) {
	row := readmodel.Row{"id": "c", "v3_recording_ids": []any{".."}}
	_, _, err := New(&memory{fail: 1, err: docstore.ErrPath}, owner).Project(row)
	if !errors.Is(err, ErrHidden) || errors.Is(err, ErrUnread) {
		t.Errorf("want hidden, got %v", err)
	}
}

// TestPairingUnknown is an untrusted capture of an owner whose document carries no date: Python
// asks Firebase Auth, Go cannot, so nobody knows whether the capture predates the owner.
func TestPairingUnknown(t *testing.T) {
	at := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	row := map[string]any{"id": "c", "capture_time_trust": "untrusted", "started_at": at}
	for name, docs := range map[string]map[string]map[string]any{
		"no document": {}, "no date": {"": {"created_at": "soon", "paired_pendants": map[string]any{"x": int64(1)}}},
	} {
		if allowed, err := New(&memory{docs: docs}, owner).Allowed(row); allowed || !errors.Is(err, ErrPairingUnknown) {
			t.Errorf("%s: %v, %v", name, allowed, err)
		}
	}
	unread := &memory{fail: 1, err: errors.New("firestore unavailable")}
	if allowed, err := New(unread, owner).Allowed(row); allowed || !errors.Is(err, ErrUnread) {
		t.Errorf("unread owner: %v, %v", allowed, err)
	}
	// Nothing to compare with the pairing: hidden without a read.
	undated := maps.Clone(row)
	delete(undated, "started_at")
	if allowed, err := New(unread, owner).Allowed(undated); allowed || err != nil || unread.reads != 1 {
		t.Errorf("undated capture: %v, %v after %d reads", allowed, err, unread.reads)
	}
}

// TestInstant is utc_datetime on the forms the cases do not hold.
func TestInstant(t *testing.T) {
	want := time.Date(2026, 12, 1, 10, 0, 0, 250000000, time.UTC)
	for _, v := range []any{want, "2026-12-01T10:00:00.250000+00:00", " 2026-12-01 10:00:00.25Z ", "2026-12-01T12:00:00.250+02:00", "2026-12-01T10:00:00.250000", 1796119200.25} {
		if at, ok := playback.StoredInstant(v); !ok || !at.Equal(want) {
			t.Errorf("%v: %v, %v", v, at, ok)
		}
	}
	want = time.Date(2026, 12, 1, 23, 30, 0, 0, time.UTC)
	for _, v := range []string{
		"2026-12-01T23:30+0000", "2026-12-01T23:30:00+00", "20261201T233000", "20261201 2330Z", "2026-12-02T01:30:00+0200",
		"2026-12-01T18:00:00,000-05:30", "2026-12-01T23:30:00.Z", "2026-12-01t23:29:59-00:00:01",
	} {
		if at, ok := playback.StoredInstant(v); !ok || !at.Equal(want) {
			t.Errorf("%v: %v, %v", v, at, ok)
		}
	}
	for _, v := range []any{
		"2026-12-01T24:00", "2026-12-01T10:60", "2026-12-01T10:00:00+24:00", "2026-12-01T1:00", "2026-12-01T10:00:00.", "2026-12-01T",
		"2026-12-01T10:0000", "2026-12-01T100", "2026-12-01T10:00+", "2026-13-01", "0000-01-01", "2026-12-0", "2026-1201",
		nil, "", "soon", true, int64(0), -1.5, 1e18, []any{}} {
		if at, ok := playback.StoredInstant(v); ok {
			t.Errorf("%v read as %v", v, at)
		}
	}
}
