package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// The recorded `detail-*-cut-*` cases (TestCorpusDetail) hold the served cards to Python. These
// tests hold what Python cannot show: the refusals, and what the check costs.

// cutCard seeds card "card" with three lines over recording "rec", whose middle was deleted.
func (f listFixture) cutCard() {
	f.t.Helper()
	at := listNow.Add(-time.Hour)
	line := func(id, text string, start, end float64) map[string]any {
		return map[string]any{"id": id, "text": text, "speaker": "SPEAKER_00", "is_user": true, "start": start, "end": end}
	}
	claim := func(start, end time.Duration) map[string]any {
		return map[string]any{"conversation_id": "card", "start": at.Add(start), "end": at.Add(end)}
	}
	f.capture("card", at, map[string]any{
		"status": "completed", "source": "omi", "has_photos": false, "v3_derived": true, "v3_recording_ids": []any{"rec"},
		"starred": true, "folder_id": "work",
		"structured": map[string]any{"title": "Synthetic title", "overview": "Synthetic overview"},
		"transcript_segments": []any{
			line("a", "kept first", 0, 2), line("b", "deleted middle", 2, 5), line("c", "kept last", 5, 7),
		},
	})
	f.capture("rec", at, map[string]any{
		"recording": true, "source": "omi", "claims": []any{claim(0, 2*time.Second), claim(5*time.Second, 7*time.Second)},
		"deleted_spans": []any{map[string]any{"start": at.Add(2 * time.Second), "end": at.Add(5 * time.Second)}},
	})
}

// The title and the overview were written from the whole transcript, so they go with the part.
func TestDetailCutsTheDeletedPart(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.cutCard()
	for _, query := range []string{poll, ""} {
		res := f.detail("card", query)
		body := res.Body.String()
		if res.Code != http.StatusOK || !strings.Contains(body, "kept first") || !strings.Contains(body, "kept last") {
			t.Errorf("%q: %d %s", query, res.Code, body)
		}
		for _, gone := range []string{"deleted middle", "Synthetic title", "Synthetic overview"} {
			if strings.Contains(body, gone) {
				t.Errorf("%q serves %q: %s", query, gone, body)
			}
		}
	}
}

// Once the deletion has gone through the card beside it, the title and the overview come from the lines that are left.
// A repeated deleted line that a later pass can bring back withholds them again.
func TestDetailServesNotesWrittenWithoutTheDeletedPart(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.cutCard()
	at := listNow.Add(-time.Hour)
	set := func(id string, patch map[string]any) {
		t.Helper()
		ref := f.bench.Raw.Doc("users/" + ownerID + "/conversations/" + id)
		snap, err := ref.Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		row := snap.Data()
		maps.Copy(row, patch)
		if _, err := ref.Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	span := func(start, end time.Duration) map[string]any {
		return map[string]any{"conversation_id": "gone", "start": at.Add(start), "end": at.Add(end)}
	}
	set("rec", map[string]any{"deleted_spans": []any{span(2*time.Second, 5*time.Second)}})
	line := func(id, text string, start, end float64) map[string]any {
		return map[string]any{"id": id, "text": text, "speaker": "SPEAKER_00", "is_user": true, "start": start, "end": end}
	}
	set("card", map[string]any{
		"transcript_segments": []any{line("a", "kept first", 0, 2), line("c", "kept last", 5, 7)}, "finished_at": at.Add(7 * time.Second),
	})
	for _, tc := range []struct {
		name  string
		marks map[string]any
		shown bool
	}{
		{"not looked at", nil, false},
		{"written again", map[string]any{"v3_clean_of_deletions": []any{"gone"}}, true},
		{"named and not stored", map[string]any{"v3_beside_unmarked": []any{map[string]any{"conversation_id": "gone", "ids": []any{"b"}}}}, true},
		{"never read", map[string]any{"v3_beside_unmarked": []any{span(5*time.Second, 7*time.Second)}}, false},
	} {
		set("card", tc.marks) // On top of the marks before it.
		for _, query := range []string{poll, ""} {
			res := f.detail("card", query)
			body := res.Body.String()
			if res.Code != http.StatusOK || !strings.Contains(body, "kept first") || strings.Contains(body, "deleted middle") {
				t.Errorf("%s %q: %d %s", tc.name, query, res.Code, body)
			}
			for _, note := range []string{"Synthetic title", "Synthetic overview"} {
				if strings.Contains(body, note) != tc.shown {
					t.Errorf("%s %q: %q shown = %v: %s", tc.name, query, note, !tc.shown, body)
				}
			}
		}
	}
	set("card", map[string]any{"v3_beside_unmarked": []any{map[string]any{"conversation_id": "gone", "ids": []any{"c"}}}})
	for _, query := range []string{poll, ""} { // It is stored, so the title can hold its words.
		body := f.detail("card", query).Body.String()
		if !strings.Contains(body, "kept first") || strings.Contains(body, "kept last") || strings.Contains(body, "Synthetic") {
			t.Errorf("named line %q: %s", query, body)
		}
	}
	set("card", map[string]any{"v3_beside_unmarked": []any{map[string]any{"conversation_id": "gone", "start": at}}})
	for _, query := range []string{poll, ""} { // Nobody can tell which line this means. The living words stay.
		if body := f.detail("card", query).Body.String(); !strings.Contains(body, "kept first") || !strings.Contains(body, "kept last") {
			t.Errorf("unreadable mark %q: %s", query, body)
		}
	}
	nameless := span(2*time.Second, 5*time.Second)
	nameless["conversation_id"] = nil
	set("rec", map[string]any{"deleted_spans": []any{nameless}})
	set("card", map[string]any{"v3_beside_unmarked": nil, "v3_clean_of_deletions": []any{nil}})
	for _, query := range []string{poll, ""} { // No card is clean of a deletion that has no id.
		if body := f.detail("card", query).Body.String(); !strings.Contains(body, "kept first") || strings.Contains(body, "Synthetic") {
			t.Errorf("deletion without an id %q: %s", query, body)
		}
	}
}

// The capture poll answers from the stored row, as Python's list does: without the lines the row names, and without the
// notes that can retell them. One that is a conversation already is not in this list.
func TestCapturePollLeavesOutTheLinesARowNames(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		ids         any
		more        map[string]any
		shown, gone []string
	}{
		"a derived row":      {"b", map[string]any{"v3_derived": true}, nil, []string{`"card"`, "Kept words", "Named words", "Its title"}},
		"its own line":       {"b", nil, []string{`"card"`, "Kept words"}, []string{"Named words", "Its title"}},
		"a line it has not":  {"elsewhere", nil, []string{`"card"`, "Kept words", "Named words", "Its title"}, nil},
		"lines nobody reads": {"b", map[string]any{"transcript_segments": []byte("not zlib"), "transcript_segments_compressed": true}, []string{`"card"`}, []string{"Its title"}},
		"nor opens":          {"b", map[string]any{"transcript_segments": "not sealed", "data_protection_level": "enhanced"}, []string{`"card"`}, []string{"Its title"}},
	} {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		row := map[string]any{
			"v3_beside_unmarked": []any{map[string]any{"conversation_id": "gone", "ids": []any{c.ids}}},
			"structured":         map[string]any{"title": "Its title", "overview": ""},
			"transcript_segments": []any{
				map[string]any{"id": "a", "text": "Kept words", "is_user": true, "start": 0., "end": 2.},
				map[string]any{"id": "b", "text": "Named words", "is_user": true, "start": 2., "end": 5.},
			},
		}
		maps.Copy(row, c.more)
		f.capture("card", listNow.Add(-30*time.Minute), row)
		res := f.poll("")
		body := res.Body.String()
		for _, word := range c.shown {
			if res.Code != http.StatusOK || !strings.Contains(body, word) {
				t.Errorf("%s: no %s: %d %s", name, word, res.Code, body)
			}
		}
		for _, word := range c.gone {
			if strings.Contains(body, word) {
				t.Errorf("%s: serves %q: %s", name, word, body)
			}
		}
	}
}

// Nobody knows which lines a row holds when they cannot be decoded, so one that names a deleted line shows nothing.
func TestDetailOfUndecodableLinesThatCanHoldANamedOne(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		ids, level string
		lines      any
		code       int
	}{
		{"", "standard", []byte("not zlib"), http.StatusOK},
		{"b", "standard", []byte("not zlib"), http.StatusNotFound},
		{"", "enhanced", []byte("not zlib"), http.StatusOK},
		{"b", "enhanced", []byte("not zlib"), http.StatusNotFound},
		{"b", "standard", []any{}, http.StatusOK}, // It can be read, and holds none.
	} {
		// With a recording that is stored no longer, the owner is shown the text without what was said about the recording.
		for _, recordings := range []any{nil, []any{"lost"}} {
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			f.capture("card", listNow.Add(-time.Hour), map[string]any{
				"status": "completed", "source": "omi", "has_photos": false, "structured": map[string]any{"title": "Synthetic title"},
				"transcript_segments": c.lines, "transcript_segments_compressed": true, "data_protection_level": c.level,
				"v3_beside_unmarked": []any{map[string]any{"conversation_id": "gone", "ids": []any{c.ids}}}, "v3_recording_ids": recordings,
			})
			for _, query := range []string{poll, ""} {
				if res := f.detail("card", query); res.Code != c.code || strings.Contains(res.Body.String(), "Synthetic title") != (c.code == http.StatusOK) {
					t.Errorf("names %q, %s %v, recordings %v, %q: %d %s", c.ids, c.level, c.lines, recordings, query, res.Code, res.Body.String())
				}
			}
		}
	}
}

// Only Firebase Auth can date this owner, and Go does not ask it: a counted 503, not a 404.
func TestDetailPairingUnknown(t *testing.T) {
	t.Parallel()
	for _, query := range []string{poll, ""} {
		f := newListFixture(t, clock.Fixed{T: listNow}, nil)
		f.capture("card", listNow.Add(-time.Hour), map[string]any{"capture_time_trust": "untrusted"})
		wantUnread(t, f.detail("card", query), f.refusedDetail(reasonPairingUnknown))
	}
}

// expiring is a request context whose deadline passes when expire is closed.
type expiring struct {
	context.Context
	expire chan struct{}
}

func (e expiring) Done() <-chan struct{} { return e.expire }

func (e expiring) Err() error {
	select {
	case <-e.expire:
		return context.DeadlineExceeded
	default:
		return e.Context.Err()
	}
}

// The deadline passes between the card and its recordings, so the whole transcript is in hand and
// nobody knows what was deleted from it: a counted refusal without a word of it. The shell answers
// 504 for a deadline of the request's own; any other failed read is the 503 of wantUnread. The marker
// comes in one batch with the card, in any order: a deadline that cuts the batch itself leaves no card
// to refuse. That answer is right too but not counted, so the test asks again.
func TestDetailCutUnread(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.cutCard()
	var ctx expiring
	f.store.docs = openStore(t, f.bench, func(collection, _, _ string, _ int) {
		if collection == "users/deleted_conversations" && ctx.Err() == nil {
			close(ctx.expire)
			time.Sleep(50 * time.Millisecond)
		}
	})
	for range 50 {
		ctx = expiring{t.Context(), make(chan struct{})}
		req := httptest.NewRequestWithContext(ctx, http.MethodGet, "/v1/conversations/card?"+poll, nil)
		req.Header.Set("Authorization", apitest.Bearer(ownerID))
		res := httptest.NewRecorder()
		f.kit.Handler().ServeHTTP(res, req)
		if strings.Contains(res.Body.String(), "kept") || strings.Contains(res.Body.String(), "deleted middle") {
			t.Fatalf("served %s", res.Body)
		}
		// The shell answers at the deadline, while the handler may still be on its way to the counter.
		for wait := 0; wait < 50 && f.refusedDetail(reasonDeletionUnread) == 0; wait++ {
			time.Sleep(20 * time.Millisecond)
		}
		counted := f.refusedDetail(reasonDeletionUnread)
		if res.Code != http.StatusGatewayTimeout || counted > 1 {
			t.Fatalf("%d, counted %v", res.Code, counted)
		}
		if counted == 1 {
			return
		}
	}
	t.Error("no deadline passed after the card was read")
}

// A failed deletion read is a retryable refusal. A client that left is not counted as one.
func TestUnreadCutIsARefusal(t *testing.T) {
	t.Parallel()
	for cause, refused := range map[error]bool{context.Canceled: false, context.DeadlineExceeded: true, docstore.ErrOwnerMismatch: true} {
		err := classify(detailAnswer(fmt.Errorf("%w: %w", disclosure.ErrUnread, cause)))
		var r refusal
		if errors.As(err, &r) != refused || refused && r.reason != reasonDeletionUnread || !refused && !errors.Is(err, cause) {
			t.Errorf("%v: %v", cause, err)
		}
	}
}

// The added cost: the card's recordings and their markers. A card without recordings, which is
// every card outside V3, costs nothing.
func TestCutReads(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("plain", listNow.Add(-time.Hour), map[string]any{"has_photos": false})
	f.cutCard()
	metered, reads := meteredStore(t, f.bench)
	f.store.docs = metered
	for _, c := range []struct {
		id   string
		want readTally
	}{{"plain", readTally{2, 1}}, {"card", readTally{3, 2}}} {
		*reads = readTally{}
		if res := f.detail(c.id, poll); res.Code != http.StatusOK || *reads != c.want {
			t.Errorf("%s: %d, read %+v, want %+v", c.id, res.Code, *reads, c.want)
		}
	}
}

// A legacy recording has no reciprocal claim. Its last line runs beyond the card,
// into a deletion which does not touch the card's nominal time.
func TestDetailHidesLegacyLinePastEnd(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	at := listNow.Add(-time.Hour)
	f.capture("card", at, map[string]any{
		"status": "completed", "source": "omi", "v3_derived": true, "v3_recording_ids": []any{"rec"},
		"transcript_segments": []any{map[string]any{"id": "a", "start": 5., "end": 9., "text": "synthetic", "is_user": true}},
	})
	f.capture("rec", at, map[string]any{
		"recording": true, "source": "omi", "claims": []any{},
		"deleted_spans": []any{map[string]any{"start": at.Add(8 * time.Second), "end": at.Add(9 * time.Second)}},
	})
	for _, q := range []string{"", poll} {
		res := f.detail("card", q)
		if res.Code != http.StatusNotFound || strings.Contains(res.Body.String(), "synthetic") {
			t.Errorf("query %q status %d, line returned %t", q, res.Code, strings.Contains(res.Body.String(), "synthetic"))
		}
	}
}

// The wire corpus masks server times. Compare the actual Firestore revisions too.
func TestDetailRevisionsAcrossBoundaryAndDeletion(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.cutCard()
	at := listNow.Add(-time.Hour)
	revision := func(id string) time.Time {
		t.Helper()
		snap, err := f.bench.Raw.Doc("users/" + ownerID + "/conversations/" + id).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		return snap.UpdateTime.UTC().Truncate(time.Microsecond)
	}
	card := revision("card")
	check := func(boundary, deleted bool, ids string) {
		t.Helper()
		from := at
		if boundary {
			from = at.Add(500 * time.Millisecond)
		}
		rec := map[string]any{
			"recording": true, "source": "omi",
			"claims": []any{map[string]any{"conversation_id": "card", "start": from, "end": at.Add(7 * time.Second)}},
		}
		if deleted {
			rec["deleted_spans"] = []any{map[string]any{"start": at.Add(2 * time.Second), "end": at.Add(5 * time.Second)}}
		}
		f.capture("rec", at, rec)
		want := card
		if deleted {
			want = revision("rec")
		}
		for _, q := range []string{"", poll} {
			res := f.detail("card", q)
			var view struct {
				Updated time.Time `json:"updated_at"`
				Starred bool      `json:"starred"`
				Folder  string    `json:"folder_id"`
				Lines   []struct {
					ID string `json:"id"`
				} `json:"transcript_segments"`
			}
			if err := json.Unmarshal(res.Body.Bytes(), &view); err != nil || res.Code != http.StatusOK {
				t.Fatalf("%q: %d, %v", q, res.Code, err)
			}
			var got string
			for _, line := range view.Lines {
				got += line.ID
			}
			if got != ids || !view.Updated.Equal(want) || !view.Starred || view.Folder != "work" {
				t.Errorf("%q: got %+v, want lines %s, revision %s, starred in work", q, view, ids, want)
			}
		}
	}
	check(true, false, "bc")
	check(false, false, "abc")
	check(false, true, "ac")
	check(true, true, "c")
}
