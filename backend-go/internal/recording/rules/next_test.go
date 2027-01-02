package rules

import (
	"math/rand/v2"
	"slices"
	"testing"
	"time"
)

func TestEveryCheckpoint(t *testing.T) {
	states := []State{Open, Sealed, Transcribing, Held, WordsSaved, Visible, Silent, NoAudio, Failed, Erased}
	home := []string{"", "transcribing", "transcribing", "transcribing", "writing_notes", "ready", "noise", "noise", "failed", ""}
	now := time.Unix(100, 0)
	// Rows are current states, columns are the newer observation. Each digit
	// indexes states above. Include regressions and terminal observations.
	transitions := [...]string{
		"0123456789", "1123456789", "2123456789", "3123456789",
		"4444454449", "5555455559", "6123456789", "7123456789",
		"8123456789", "9999999999",
	}
	for i, s := range states {
		row := Next(Row{}, Fact{State: s, At: now, WordsRev: 1})
		if row.State != s || HomeStep(row) != home[i] {
			t.Fatalf("initial %s: %+v", s, row)
		}
		for j, to := range states {
			f := Fact{State: to, At: now.Add(time.Second), WordsRev: 2}
			got := Next(row, f)
			if got.State != states[transitions[i][j]-'0'] || got != Next(got, f) || got.DeadlineAt.IsZero() == got.State.Pending() || (s == Erased && got != row) || (got.State == Visible && got.WordsRev != got.ShownRev) || (got.State == Failed && got.Reason == "") {
				t.Errorf("%s -> %s: %+v", s, to, got)
			}
		}
	}
}

// Workerd records why it deferred a due row. Any newer checkpoint makes the row active again.
func TestEveryNewCheckpointClearsADeferral(t *testing.T) {
	for _, from := range []State{Open, Sealed, WordsSaved} {
		for _, to := range []State{Open, Sealed, WordsSaved} {
			if from == WordsSaved && to != WordsSaved {
				continue // Published words outrank both.
			}
			r := Next(Row{}, Fact{State: from, Engine: "go", At: time.Unix(1, 0), WordsRev: 1})
			r.Reason, r.DeadlineAt = "held_6h", time.Unix(30000, 0)
			if got := Next(r, Fact{State: to, Engine: "go", At: time.Unix(2, 0), WordsRev: 2}); got.Reason != "" || !got.DeadlineAt.Equal(time.Unix(602, 0)) {
				t.Errorf("%s -> %s kept %q until %v", from, to, got.Reason, got.DeadlineAt)
			}
		}
	}
}

func fold(facts []Fact) Row {
	r := Row{Owner: "owner", Span: "span", Origin: "span", Conversation: "span", Engine: "python"}
	for _, f := range facts {
		r = Next(r, f)
	}
	return r
}

func TestDeliveryOrder(t *testing.T) {
	at := func(s int64) time.Time { return time.Unix(s, 0) }
	for _, c := range []struct {
		name  string
		facts []Fact
		want  Row
	}{
		{"newer words with an older clock", []Fact{
			{State: Visible, At: at(9), WordsRev: 1}, {State: WordsSaved, At: at(5), WordsRev: 2},
		}, Row{State: WordsSaved, WordsRev: 2, ShownRev: 1, ObservedAt: at(5), DeadlineAt: at(605)}},
		{"words after a newer silence", []Fact{
			{State: Silent, At: at(9), WordsRev: 9}, {State: WordsSaved, At: at(5), WordsRev: 5},
		}, Row{State: WordsSaved, WordsRev: 5, ObservedAt: at(5), DeadlineAt: at(605)}},
		{"an old card under newer words", []Fact{
			{State: WordsSaved, At: at(9), WordsRev: 9}, {State: Visible, At: at(5), WordsRev: 5},
		}, Row{State: WordsSaved, WordsRev: 9, ShownRev: 5, ObservedAt: at(9), DeadlineAt: at(609)}},
		{"a seal that replaces a failure", []Fact{
			{State: Transcribing, At: at(1)}, {State: Failed, At: at(2)}, {State: Sealed, At: at(3)},
		}, Row{State: Sealed, ObservedAt: at(3), DeadlineAt: at(603)}},
		{"late audio disproves its absence", []Fact{
			{State: NoAudio, At: at(9)}, {State: Sealed, At: at(5), AudioBytes: 8},
		}, Row{State: Sealed, AudioBytes: 8, ObservedAt: at(9), DeadlineAt: at(609)}},
	} {
		c.want.Owner, c.want.Span, c.want.Origin, c.want.Conversation, c.want.Engine = "owner", "span", "span", "span", "python"
		permute(c.facts, func(facts []Fact) {
			if got := fold(facts); got != c.want {
				t.Errorf("%s: %+v\n gave %+v\n want %+v", c.name, facts, got, c.want)
			}
		})
	}
}

func TestGoLateFrameOrder(t *testing.T) {
	seal := Fact{State: Sealed, Engine: "go", At: time.Unix(2, 0)}
	for _, tc := range []struct {
		at   int64
		want State
	}{
		{1, Sealed},
		{2, Sealed},
		{3, Open},
	} {
		frame := Fact{State: Open, Engine: "go", At: time.Unix(tc.at, 0)}
		facts := []Fact{seal, frame}
		checkOrder(t, facts, 1)
		if got := fold(facts); got.State != tc.want || !got.DeadlineAt.Equal(got.ObservedAt.Add(10*time.Minute)) {
			t.Errorf("frame at %d: %+v", tc.at, got)
		}
	}
}

// permute visits every ordering in place.
func permute(facts []Fact, visit func([]Fact)) {
	var step func(int)
	step = func(k int) {
		if k == len(facts) {
			visit(facts)
			return
		}
		for i := k; i < len(facts); i++ {
			facts[k], facts[i] = facts[i], facts[k]
			step(k + 1)
			facts[k], facts[i] = facts[i], facts[k]
		}
	}
	step(0)
}

// decodeFacts reads four bytes a fact. The small ranges force equal clocks,
// revisions, sessions and origins.
func decodeFacts(seq []byte) []Fact {
	states := []State{Open, Sealed, Transcribing, Held, WordsSaved, Visible, Silent, NoAudio, Failed, Erased}
	var facts []Fact
	for b := range slices.Chunk(seq, 4) {
		if len(b) < 4 {
			break
		}
		start := float64(b[2] >> 6)
		facts = append(facts, Fact{
			State: states[int(b[0])%len(states)], At: time.Unix(int64(b[1]%4+1), 0),
			Engine: []string{"go", "python", ""}[int(b[0]>>4)%3], Origin: []OriginID{"", "a", "b", "span"}[b[1]>>2&3],
			Session: []string{"", "s", "t"}[int(b[1]>>4)%3], WordsRev: int64(b[2] & 3), PartsRev: int64(b[2] >> 2 & 3),
			AudioBytes: int64(b[3] & 1), CaptureStart: start, CaptureEnd: start + float64(b[3]>>1&3) - 1,
		})
	}
	return facts
}

func checkOrder(t *testing.T, facts []Fact, seed uint64) {
	t.Helper()
	want := fold(facts)
	random := rand.New(rand.NewPCG(seed, 1))
	check := func(order []Fact) {
		if got := fold(order); got != want {
			t.Fatalf("order changed the result\n %+v\n %+v\n gave %+v\n want %+v", facts, order, got, want)
		}
	}
	order := slices.Clone(facts)
	slices.Reverse(order)
	check(order)
	for range 4 {
		random.Shuffle(len(order), func(i, j int) { order[i], order[j] = order[j], order[i] })
		check(order)
	}
	// At-least-once delivery can repeat any fact after the others.
	check(slices.Concat(order, facts))
	if want.State != "" && (want.State.Pending() == want.DeadlineAt.IsZero() || want.ShownRev > want.WordsRev ||
		want.State == Visible && want.ShownRev != want.WordsRev || want.State == NoAudio && want.AudioBytes > 0) {
		t.Fatalf("migration 028 refuses %+v", want)
	}
}

func FuzzDeliveryOrder(f *testing.F) {
	f.Add([]byte{5, 3, 1, 0, 4, 1, 2, 0}, uint64(1))
	f.Add([]byte{7, 3, 0, 0, 2, 1, 0, 0, 1, 0, 0, 1}, uint64(2))
	f.Fuzz(func(t *testing.T, seq []byte, seed uint64) {
		checkOrder(t, decodeFacts(seq[:min(len(seq), 48)]), seed)
	})
}

// The seeded walk runs in every go test, which never explores the fuzz target.
func TestDeliveryOrderSeeded(t *testing.T) {
	random := rand.New(rand.NewPCG(11601, 1))
	for seed := range uint64(20000) {
		seq := make([]byte, 4*(2+random.IntN(5)))
		for i := range seq {
			seq[i] = byte(random.Uint32())
		}
		checkOrder(t, decodeFacts(seq), seed)
	}
}
