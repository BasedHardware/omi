package rules

import (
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
		"0123456789", "1123456789", "2223456789", "3323456789",
		"4444454449", "5555455559", "6123456789", "7123456789",
		"8123456789", "9999999999",
	}
	for i, s := range states {
		row := Next(Row{}, Fact{State: s, At: now, WordsRev: 1}, now)
		if row.State != s || HomeStep(row) != home[i] {
			t.Fatalf("initial %s: %+v", s, row)
		}
		for j, to := range states {
			f := Fact{State: to, At: now.Add(time.Second), WordsRev: 2}
			got := Next(row, f, now)
			if got.State != states[transitions[i][j]-'0'] || got != Next(got, f, now.Add(time.Hour)) || got.DeadlineAt.IsZero() == got.State.Pending() || (s == Erased && got != row) || (got.State == Visible && got.WordsRev != got.ShownRev) || (got.State == Failed && got.Reason == "") {
				t.Errorf("%s -> %s: %+v", s, to, got)
			}
		}
	}
}

func FuzzReplay(f *testing.F) {
	f.Add([]byte{0, 1, 3, 2, 4, 5, 7, 8, 9})
	f.Fuzz(func(t *testing.T, seq []byte) {
		states := []State{Open, Sealed, Transcribing, Held, WordsSaved, Visible, Silent, NoAudio, Failed, Erased}
		var r Row
		for pass := range 2 {
			before := r
			for i, n := range seq {
				at := time.Unix(int64(i+1), 0)
				r = Next(r, Fact{State: states[int(n)%len(states)], At: at, WordsRev: int64(i + 1)}, at.Add(time.Duration(pass)*time.Hour))
			}
			if pass == 1 && before != r {
				t.Fatalf("replayed %+v into %+v", before, r)
			}
		}
	})
}
