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
)

const owner = "synthetic-uid-1"

// oracleCase is one card and what Python's own functions answered for it (testdata/oracle.py).
type oracleCase struct {
	Store   map[string]map[string]any `json:"store"`
	Card    map[string]any            `json:"card"`
	Allowed bool                      `json:"allowed"`
	// Listed is the stored card less the lines it names, or nil where that is the card itself.
	Listed    map[string]any `json:"listed"`
	Undecoded bool           `json:"undecoded"`
	Then      *struct {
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
		cases[i].Listed = stored(t, cases[i].Listed)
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
		out[i] = docstore.Snapshot{Exists: true, Fields: map[string]any{}, UpdateTime: as[time.Time](doc["$written"])}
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
		if c.Undecoded {
			continue // Whoever decoded it knows; see TestListedAsPython and the detail read.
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

// TestListedAsPython holds Listed to without_named_lines over the same cards: the row itself, or the same shorter one.
func TestListedAsPython(t *testing.T) {
	kinds := map[string]int{}
	for i, c := range loadCases(t) {
		before := maps.Clone(c.Card)
		row := Listed(c.Card, c.Undecoded)
		kind := "shorter"
		want := c.Listed
		if want == nil {
			want, kind = c.Card, "same"
		}
		if c.Undecoded {
			kind += ", undecoded"
		}
		kinds[kind]++
		if !readmodeltest.Same(map[string]any(row), want) || !readmodeltest.Same(before, c.Card) {
			t.Errorf("case %d:\n  Python %v\n  Go     %v", i, want, row)
		}
	}
	t.Logf("%v", kinds)
	for _, kind := range []string{"same", "shorter", "same, undecoded", "shorter, undecoded"} {
		if kinds[kind] < 5 {
			t.Errorf("only %d cases are %s", kinds[kind], kind)
		}
	}
}

// TestPauseBetweenRecordings: the silence between two recordings joins them, unless another conversation claims a part of
// them that nobody can place.
func TestPauseBetweenRecordings(t *testing.T) {
	at := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	claim := func(id string, start, end int) map[string]any {
		return map[string]any{"conversation_id": id, "start": at.Add(time.Duration(start) * time.Second), "end": at.Add(time.Duration(end) * time.Second)}
	}
	card := readmodel.Row{"id": "c", "started_at": at, "finished_at": at.Add(time.Minute), "v3_recording_ids": []any{"r0", "r1"},
		"structured": map[string]any{"title": "Synthetic title"}, "transcript_segments": []any{map[string]any{"id": "s", "start": 1.0, "end": 9.0, "text": "Synthetic."}}}
	for elsewhere, whole := range map[bool]bool{false: true, true: false} {
		claims := []any{claim("c", 40, 60)}
		if elsewhere {
			claims = append(claims, map[string]any{"conversation_id": "n"})
		}
		docs := map[string]map[string]any{
			"conversations/r0": {"id": "r0", "recording": true, "claims": []any{claim("c", 0, 10)}},
			"conversations/r1": {"id": "r1", "recording": true, "claims": claims},
			"":                 {"created_at": at.Add(-time.Hour)},
		}
		_, reduced, err := New(&memory{docs: docs}, owner).Project(card)
		if err != nil || reduced == whole {
			t.Errorf("claimed elsewhere %v: reduced = %v, %v", elsewhere, reduced, err)
		}
	}
}

// TestNamedLine is a card that names a deleted line it still stores: the answer lacks the line and replaces the copy a
// client holds. A legacy card, which none of its recordings names, is not answered at all.
func TestNamedLine(t *testing.T) {
	at := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	line := func(id string, start float64) any {
		return map[string]any{"id": id, "start": start, "end": start + 5, "text": "Synthetic."}
	}
	for _, claimed := range []bool{true, false} {
		for _, named := range []bool{true, false} {
			recording := map[string]any{"id": "r0", "recording": true, "claims": []any{}, "$written": at.Add(time.Hour)}
			if claimed {
				recording["claims"] = []any{map[string]any{"conversation_id": "c", "start": at, "end": at.Add(time.Minute)}}
			}
			card := readmodel.Row{"id": "c", "started_at": at, "finished_at": at.Add(time.Minute), "updated_at": at.Add(2 * time.Minute),
				"v3_recording_ids": []any{"r0"}, "structured": map[string]any{"title": "Synthetic title"},
				"transcript_segments": []any{line("s1", 1), line("s2", 20)}}
			if named {
				card["v3_beside_unmarked"] = []any{map[string]any{"conversation_id": "gone", "ids": []any{"s1"}}}
			}
			docs := map[string]map[string]any{"conversations/r0": recording, "": {"created_at": at.Add(-time.Hour)}}
			shown, reduced, err := New(&memory{docs: docs}, owner).Project(card)
			switch {
			case named && !claimed:
				if !errors.Is(err, ErrHidden) {
					t.Errorf("a legacy card with a named line: %v, %v", shown, err)
				}
			case named:
				left := as[[]any](shown["transcript_segments"])
				if err != nil || !reduced || len(left) != 1 || as[map[string]any](left[0])["id"] != "s2" {
					t.Errorf("a card with a named line: %v, %v", shown, err)
				}
				if newer := as[time.Time](shown["updated_at"]); !newer.Equal(at.Add(time.Hour)) {
					t.Errorf("the card less its named line is from %v", shown["updated_at"])
				}
			default:
				if lines := as[[]any](shown["transcript_segments"]); err != nil || len(lines) != 2 {
					t.Errorf("a card that names nothing, claimed %v: %v, %v", claimed, shown, err)
				}
			}
		}
	}
}

// TestAListedCardAsksForTheLinesItNames is a page's card, read without its lines. When it names a deleted one, by id or by
// time, only the lines tell what stays.
func TestAListedCardAsksForTheLinesItNames(t *testing.T) {
	at := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	lost := errors.New("synthetic")
	lines := []any{map[string]any{"id": "s1", "start": 1.0, "end": 5.0, "text": "Synthetic."},
		map[string]any{"id": "s2", "start": 20.0, "end": 25.0, "text": "Synthetic."}}
	marks := map[string]map[string]any{"nothing": nil, "an id": {"conversation_id": "gone", "ids": []any{"s1"}},
		"a time":        {"conversation_id": "gone", "start": at, "end": at.Add(10 * time.Second)},
		"another's id":  {"conversation_id": "gone", "ids": []any{"s9"}},
		"a time before": {"conversation_id": "gone", "start": at.Add(-time.Hour), "end": at.Add(-time.Minute)}}
	for name, mark := range marks {
		for _, recorded := range []bool{true, false} {
			card := readmodel.Row{"id": "c", "started_at": at, "finished_at": at.Add(time.Minute), "updated_at": at,
				"structured": map[string]any{"title": "Synthetic title"}}
			docs := map[string]map[string]any{"": {"created_at": at.Add(-time.Hour)}}
			if recorded {
				card["v3_recording_ids"] = []any{"r0"}
				docs["conversations/r0"] = map[string]any{"id": "r0", "recording": true,
					"claims": []any{map[string]any{"conversation_id": "c", "start": at, "end": at.Add(time.Minute)}}}
			}
			if mark != nil {
				card["v3_beside_unmarked"] = []any{mark}
			}
			asked := 0
			view, err := OwnerPage(&memory{docs: docs}, owner).ProjectListed(card, func() ([]any, error) { asked++; return lines, nil })
			cut, shown := name == "an id" || name == "a time", as[map[string]any](view["structured"])["title"]
			if err != nil || asked == 0 != (mark == nil) || cut == (shown == "Synthetic title") {
				t.Errorf("%s, recorded %v: asked %d, title %q, %v", name, recorded, asked, shown, err)
			}
			if left := as[[]any](view["transcript_segments"]); cut && (len(left) != 1 || as[map[string]any](left[0])["id"] != "s2") {
				t.Errorf("%s, recorded %v: %d lines left", name, recorded, len(left))
			}
			if _, changed := card["transcript_segments"]; changed {
				t.Errorf("%s, recorded %v: the stored row was changed", name, recorded)
			}
			_, err = OwnerPage(&memory{docs: docs}, owner).ProjectListed(card, func() ([]any, error) { return nil, lost })
			if mark != nil != errors.Is(err, lost) {
				t.Errorf("%s, recorded %v, lines lost: %v", name, recorded, err)
			}
		}
	}
}

// TestAPageWithholdsWhatARecordingLost is a card with a recording that may no longer be shown, although its time lies
// elsewhere: nobody can tell that the title says nothing of it.
func TestAPageWithholdsWhatARecordingLost(t *testing.T) {
	at := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	for _, erased := range []bool{true, false} {
		claims := []any{map[string]any{"conversation_id": "c", "start": at, "end": at.Add(time.Minute)}}
		docs := map[string]map[string]any{"": {"created_at": at.Add(-time.Hour)},
			"conversations/r0": {"id": "r0", "recording": true, "claims": claims},
			"conversations/r1": {"id": "r1", "recording": true, "claims": claims, "v3_audio_erased": erased,
				"started_at": at.Add(-time.Hour), "finished_at": at.Add(-time.Minute)}}
		card := readmodel.Row{"id": "c", "started_at": at, "finished_at": at.Add(time.Minute), "v3_recording_ids": []any{"r0", "r1"},
			"structured": map[string]any{"title": "Synthetic title"}, "transcript_segments": []any{
				map[string]any{"id": "s1", "start": 1.0, "end": 5.0, "text": "Synthetic."}}}
		view, _, err := OwnerPage(&memory{docs: docs}, owner).Project(card)
		if shown := as[map[string]any](view["structured"])["title"]; err != nil || erased == (shown == "Synthetic title") {
			t.Errorf("erased %v: title %q, %v", erased, shown, err)
		}
	}
}

// TestAWordWhereTheCardEndsAndADeletedTimeBegins is a word at a single instant there. It goes, and the copy a client holds
// is replaced, when the card itself names that time. A time that only the recording names does not reach it.
func TestAWordWhereTheCardEndsAndADeletedTimeBegins(t *testing.T) {
	at := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	end, written, read := at.Add(time.Minute), at.Add(2*time.Minute), at.Add(time.Hour)
	gone := map[string]any{"conversation_id": "gone", "start": end, "end": end.Add(15 * time.Second)}
	for _, c := range []struct {
		name                         string
		recorded, claimed, byTheCard bool
		lines                        int
		from                         time.Time
	}{
		{"no recording", false, false, true, 1, written},
		{"its time, named by the card", true, true, true, 1, read},
		{"its time, named by the recording", true, true, false, 1, written},
		{"a legacy card that names it", true, false, true, 0, written},
		{"a legacy card whose recording names it", true, false, false, 2, written},
	} {
		recording := map[string]any{"id": "r0", "recording": true, "claims": []any{}, "$written": read}
		card := readmodel.Row{"id": "c", "started_at": at, "finished_at": end, "updated_at": written, "transcript_segments": []any{
			map[string]any{"id": "line", "start": 20.0, "end": 25.0, "text": "Synthetic."},
			map[string]any{"id": "word", "start": 60.0, "end": 60.0, "text": "Synthetic."}}}
		if c.recorded {
			card["v3_recording_ids"] = []any{"r0"}
		}
		if c.claimed {
			recording["claims"] = []any{map[string]any{"conversation_id": "c", "start": at, "end": end}}
		}
		if c.byTheCard {
			card["v3_beside_unmarked"] = []any{gone}
		} else {
			recording["deleted_spans"] = []any{gone}
		}
		docs := map[string]map[string]any{"conversations/r0": recording, "": {"created_at": at.Add(-time.Hour)}}
		shown, _, err := New(&memory{docs: docs}, owner).Project(card)
		if hidden := errors.Is(err, ErrHidden); hidden != (c.lines == 0) || err != nil && !hidden {
			t.Errorf("%s: %v", c.name, err)
			continue
		}
		if lines := as[[]any](shown["transcript_segments"]); len(lines) != c.lines {
			t.Errorf("%s: %v", c.name, lines)
		}
		if from := as[time.Time](shown["updated_at"]); c.lines == 1 && !from.Equal(c.from) {
			t.Errorf("%s: from %v", c.name, from)
		}
		if paged, _, err := OwnerPage(&memory{docs: docs}, owner).Project(card); c.byTheCard && (errors.Is(err, ErrHidden) != (c.lines == 0) || len(as[[]any](paged["transcript_segments"])) != c.lines) {
			t.Errorf("%s, on a page: %v, %v", c.name, paged["transcript_segments"], err)
		}
	}
}

// TestACardThatEndsBeforeItStarts is an old card without a claim. Its own clock says nothing, so its lines tell whether a
// time that was deleted in its recording reaches it.
func TestACardThatEndsBeforeItStarts(t *testing.T) {
	at := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	line := map[string]any{"id": "line", "start": 1.0, "end": 6.0, "text": "Synthetic."}
	for _, c := range []struct {
		name  string
		lines []any
		away  time.Duration
		shown bool
	}{
		{"deleted elsewhere", []any{line}, 50 * time.Second, true},
		{"deleted at its line", []any{line}, 5 * time.Second, false},
		{"nothing tells", []any{}, 50 * time.Second, false},
		{"a line without a time", []any{line, map[string]any{"id": "x", "text": "Synthetic."}}, 50 * time.Second, false},
	} {
		gone := map[string]any{"conversation_id": "gone", "start": at.Add(c.away), "end": at.Add(c.away + time.Second)}
		docs := map[string]map[string]any{"": {"created_at": at.Add(-time.Hour)},
			"conversations/r0": {"id": "r0", "recording": true, "claims": []any{}, "deleted_spans": []any{gone}}}
		card := readmodel.Row{"id": "c", "started_at": at, "finished_at": at.Add(-5 * time.Second), "updated_at": at,
			"structured": map[string]any{"title": "Synthetic title"}, "v3_recording_ids": []any{"r0"}, "transcript_segments": c.lines}
		shown, _, err := New(&memory{docs: docs}, owner).Project(card)
		whole := err == nil && len(as[[]any](shown["transcript_segments"])) == 1 && as[map[string]any](shown["structured"])["title"] == "Synthetic title"
		if whole != c.shown || !c.shown && !errors.Is(err, ErrHidden) {
			t.Errorf("%s: %v, %v", c.name, shown, err)
		}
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

// Speech recognition can time a word at a single instant. On the edge of a deleted time nobody can tell on which side it was
// said, also where the card ends.
func TestAListedWordOnTheEdgeOfADeletedTime(t *testing.T) {
	at := time.Date(2026, 12, 1, 10, 0, 0, 0, time.UTC)
	for _, c := range []struct {
		word       float64
		start, end int
		stays      bool
	}{{19, 20, 30, true}, {20, 20, 30, false}, {25, 20, 30, false}, {30, 20, 30, false}, {31, 20, 30, true}, {60, 60, 75, false}, {60, 61, 75, true}} {
		mark := map[string]any{"conversation_id": "gone", "start": at.Add(time.Duration(c.start) * time.Second), "end": at.Add(time.Duration(c.end) * time.Second)}
		row := readmodel.Row{"started_at": at, "finished_at": at.Add(time.Minute), "v3_beside_unmarked": []any{mark},
			"transcript_segments": []any{map[string]any{"id": "word", "start": c.word, "end": c.word, "text": "Synthetic."}}}
		if got := len(as[[]any](Listed(row, false)["transcript_segments"])) == 1; got != c.stays {
			t.Errorf("at %v beside %d to %d: stays = %v", c.word, c.start, c.end, got)
		}
	}
}
