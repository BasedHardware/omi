package disclosure

import (
	"bytes"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// Answers recorded from read_card(owner=True), read_card(owner=False) and
// project_card over the same synthetic documents. Reads count document keys,
// including absences, not RPCs (a masked Firestore query may bill less).
type partAnswer struct {
	Lines []any  `json:"lines"`
	Title string `json:"title"`
	Whole bool   `json:"whole"`
}

type partCase struct {
	Name   string                    `json:"name"`
	Card   readmodel.Row             `json:"card"`
	Store  map[string]map[string]any `json:"store"`
	Owner  partAnswer                `json:"owner"`
	Share  partAnswer                `json:"share"`
	Export partAnswer                `json:"export"`
	Hidden map[string]int            `json:"hidden"`
	Reads  int                       `json:"reads"`
}

func (tc partCase) compare(t *testing.T, mode string, want partAnswer) {
	t.Helper()
	m := &memory{docs: tc.Store}
	cards := New(m, owner)
	hidden := map[string]int{}
	cards.Hidden = func(reason string, n int) { hidden[reason] += n }
	project := cards.ProjectShared
	if mode == "owner" {
		project = cards.Project
	}
	row, reduced, err := project(tc.Card)
	if err != nil && !errors.Is(err, ErrHidden) || errors.Is(err, ErrHidden) != (want.Lines == nil) {
		t.Errorf("%s %s: unexpected result %v, want hidden %t", tc.Name, mode, err, want.Lines == nil)
	}
	got := partAnswer{as[[]any](row["transcript_segments"]), as[string](as[map[string]any](row["structured"])["title"]), row != nil && !reduced}
	if got.Title != want.Title || got.Whole != want.Whole || !readmodeltest.Same(got.Lines, want.Lines) || !maps.Equal(hidden, tc.Hidden) || m.keys != tc.Reads {
		t.Errorf("%s %s: got %+v %v %d reads, want %+v %v %d", tc.Name, mode, got, hidden, m.keys, want, tc.Hidden, tc.Reads)
	}
}

func partCases(t *testing.T) *json.Decoder {
	t.Helper()
	raw, err := os.ReadFile("testdata/parts.jsonl")
	if err != nil {
		t.Fatal(err)
	}
	return json.NewDecoder(bytes.NewReader(raw))
}

func nextPartCase(t *testing.T, dec *json.Decoder) partCase {
	t.Helper()
	var tc partCase
	if err := dec.Decode(&tc); err != nil {
		t.Fatal(err)
	}
	tc.Card = stored(t, tc.Card)
	for key, doc := range tc.Store {
		tc.Store[key] = stored(t, doc)
	}
	return tc
}

func TestMergedParts(t *testing.T) {
	dec := partCases(t)
	count, reads := 0, 0
	for dec.More() {
		tc := nextPartCase(t, dec)
		tc.compare(t, "owner", tc.Owner)
		tc.compare(t, "share", tc.Share)
		tc.compare(t, "export", tc.Export)
		reads += tc.Reads * 3
		count++
	}
	if count == 0 {
		t.Fatal("no recorded cards")
	}
	t.Logf("%d cards, %d projections, %d document keys", count, count*3, reads)
}

func TestUnreadPartEvidence(t *testing.T) {
	tc := nextPartCase(t, partCases(t))
	// After recording and marker: hold, part rows, part markers.
	for _, n := range []int{3, 4, 5} {
		m := &memory{docs: tc.Store, fail: n, err: errors.New("offline")}
		if view, _, err := New(m, owner).Project(tc.Card); !errors.Is(err, ErrUnread) || view != nil {
			t.Errorf("failure on read %d: got %v, %v", n, view, err)
		}
	}
}
