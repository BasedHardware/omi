package seqsearch

import (
	"io"
	"slices"
	"testing"
	"time"
)

func TestSearchFindsShrinksAndRepeats(t *testing.T) {
	// It breaks whenever a piece is sent after a title edit, among other events.
	run := func(events []Event) Result {
		i := slices.IndexFunc(events, func(e Event) bool { return e.Op == Title })
		if i < 0 || !slices.ContainsFunc(events[i:], func(e Event) bool { return e.Op == Upload }) {
			return Result{Edges: []string{"a | b | c"}}
		}
		return Result{Broken: []Broken{{"words-once", "rec0piece1q is shown 2 times"}}}
	}
	var lines []string
	for range 2 {
		found := Search(Config{Seed: 7, Length: 24, Runs: 60, Now: time.Now, Log: io.Discard}, run).Failures
		if len(found) != 1 || len(found[0].Events) != 2 {
			t.Fatalf("want one failure of two events, got %+v", found)
		}
		lines = append(lines, Format(found[0].Events))
	}
	if again, err := Parse(lines[0]); err != nil || lines[1] != Format(again) {
		t.Errorf("%q came back as %v, %v", lines, again, err)
	}
	if _, err := Parse("up:9:0:1:gpu"); err == nil {
		t.Error("an unknown recording was accepted")
	}
}

func TestPromises(t *testing.T) {
	p, live := Piece{0, 0}, Piece{1, 1}
	card := func(tokens ...string) Card {
		return Card{ID: "c", Title: "mine", Tokens: tokens, Noted: tokens, NoteRuns: 1, People: map[string]string{p.Token(): "ann"}}
	}
	for name, c := range map[string]struct {
		change func(*Model, *View)
		want   []string
	}{
		"all is well":    {func(*Model, *View) {}, nil},
		"lost words":     {func(_ *Model, v *View) { v.Cards[0].Tokens = nil }, []string{"words-once", "true-reason"}},
		"twice":          {func(_ *Model, v *View) { v.Cards = []Card{card(p.Token(), p.Token())} }, []string{"words-once"}},
		"false failure":  {func(_ *Model, v *View) { v.Uploads = map[Piece]UploadState{p: {Failed: true}} }, []string{"true-reason"}},
		"stuck":          {func(_ *Model, v *View) { v.Uploads = map[Piece]UploadState{p: {Busy: true}} }, []string{"nothing-stuck"}},
		"lost edits":     {func(m *Model, _ *View) { m.Titles["c"], m.People[p.Token()] = "x", "bo" }, []string{"edits-survive", "edits-survive"}},
		"paid twice":     {func(m *Model, _ *View) { m.Of(p).Sends++ }, []string{"pays-once"}},
		"stale notes":    {func(_ *Model, v *View) { v.Cards[0].Noted = nil }, []string{"notes-cover-words"}},
		"mixed":          {func(m *Model, v *View) { v.Cards = []Card{card(p.Token(), live.Token())} }, []string{"recordings-apart"}},
		"not repeatable": {func(_ *Model, v *View) { v.Again = &View{} }, []string{"repeat-changes-nothing"}},
		"live gone":      {func(m *Model, _ *View) { m.Live[3] = true }, slices.Repeat([]string{"live-words-kept"}, Pieces)},
	} {
		m, v := NewModel(), View{Cards: []Card{card(p.Token())}, Uploads: map[Piece]UploadState{p: {}}}
		*m.Of(p) = Fate{Accepted: true, Sends: 1, Vendor: 1, told: true, heard: true}
		m.Titles["c"], m.People[p.Token()] = "mine", "ann"
		c.change(m, &v)
		var got []string
		for _, b := range Check(m, v) {
			got = append(got, b.Promise)
		}
		if !slices.Equal(got, c.want) {
			t.Errorf("%s: broke %v, want %v", name, got, c.want)
		}
	}
}
