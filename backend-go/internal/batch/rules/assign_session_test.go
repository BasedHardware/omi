package rules

import (
	"slices"
	"testing"
	"time"
)

type sessionLine struct {
	start, end  float64
	text, scope string
}

func sessionRows(lines ...sessionLine) []any {
	rows := make([]any, len(lines))
	for i, line := range lines {
		rows[i] = AssignmentRow{"id": line.text, "text": line.text, "start": line.start, "end": line.end,
			"speaker": "SPEAKER_00", "speaker_id": int64(0), "speaker_id_scope": line.scope}
	}
	return rows
}

// sessionChunk is a finished chunk whose result is one line, in capture time.
func sessionChunk(start, end float64, line sessionLine) SessionSpan {
	scope := "final:batch:" + line.text
	line.start, line.end, line.scope = line.start-start, line.end-start, scope
	return SessionSpan{Start: start, End: end, Scope: scope, Incoming: AssignmentRow{
		"id": line.text, "started_at": partAt(start), "transcript_segments": sessionRows(line)}}
}

func partAt(seconds float64) time.Time {
	return time.UnixMicro(int64(seconds * 1e6)).UTC()
}

func TestRebuildSessionKeepsLinesNoResultCovers(t *testing.T) {
	a := sessionChunk(1, 16, sessionLine{2, 15, "a", ""})
	b := sessionChunk(16, 31, sessionLine{17, 30, "b", ""})
	far := sessionChunk(18, 31, sessionLine{19, 30, "far", ""})
	for name, tc := range map[string]struct {
		old   sessionLine
		spans []SessionSpan
		want  []string
	}{
		"inside":                      {sessionLine{5, 9, "old", ""}, []SessionSpan{a}, []string{"a"}},
		"earlier Python sync inside":  {sessionLine{5, 9, "old", "sync:x"}, []SessionSpan{a}, []string{"a"}},
		"past the end":                {sessionLine{11, 17, "old", ""}, []SessionSpan{a}, []string{"a", "old"}},
		"past the start":              {sessionLine{0, 6, "old", ""}, []SessionSpan{a}, []string{"old", "a"}},
		"just over the end":           {sessionLine{11, 16.05, "old", ""}, []SessionSpan{a}, []string{"a", "old"}},
		"short, just past the end":    {sessionLine{16.02, 16.09, "old", ""}, []SessionSpan{a}, []string{"a", "old"}},
		"short, just before start":    {sessionLine{0.93, 0.99, "old", ""}, []SessionSpan{a}, []string{"old", "a"}},
		"touching the end":            {sessionLine{16, 16.05, "old", ""}, []SessionSpan{a}, []string{"a", "old"}},
		"touching the start":          {sessionLine{0.95, 1, "old", ""}, []SessionSpan{a}, []string{"old", "a"}},
		"up to both edges":            {sessionLine{1, 16, "old", ""}, []SessionSpan{a}, []string{"a"}},
		"no duration, inside":         {sessionLine{5, 5, "old", ""}, []SessionSpan{a}, []string{"a"}},
		"no duration, at the end":     {sessionLine{16, 16, "old", ""}, []SessionSpan{a}, []string{"a", "old"}},
		"no duration, at the start":   {sessionLine{1, 1, "old", ""}, []SessionSpan{a}, []string{"old", "a"}},
		"no duration, just outside":   {sessionLine{16.05, 16.05, "old", ""}, []SessionSpan{a}, []string{"a", "old"}},
		"join":                        {sessionLine{14, 19, "old", ""}, []SessionSpan{a, b}, []string{"a", "b"}},
		"join, middle on the seam":    {sessionLine{14, 18, "old", ""}, []SessionSpan{a, b}, []string{"a", "b"}},
		"gap in the middle":           {sessionLine{14, 20, "old", ""}, []SessionSpan{a, far}, []string{"a", "old", "far"}},
		"gap, mostly inside one side": {sessionLine{10, 17, "old", ""}, []SessionSpan{a, far}, []string{"a", "old", "far"}},
		"another upload's line":       {sessionLine{5, 9, "old", "final:batch:other"}, []SessionSpan{a}, []string{"a", "old"}},
	} {
		t.Run(name, func(t *testing.T) {
			current := AssignmentRow{"started_at": partAt(0), "transcript_segments": sessionRows(tc.old)}
			for range 3 { // Every later flush replays the same results over the published document.
				rows := RebuildSession(current, partAt(0), tc.spans)
				var got []string
				next := make([]any, len(rows))
				for i, row := range rows {
					got = append(got, assignText(row, "text"))
					next[i] = row
				}
				if !slices.Equal(got, tc.want) {
					t.Fatalf("got %v, want %v", got, tc.want)
				}
				current["transcript_segments"] = next
			}
		})
	}
}

// The seam between touching chunks is never exact: neither side may miss the line.
func TestRebuildSessionSeamBetweenChunksLeavesNoCopy(t *testing.T) {
	a := sessionChunk(1, 15.96, sessionLine{2, 15, "a", ""})
	b := sessionChunk(16.04, 31, sessionLine{17, 30, "b", ""})
	for name, tc := range map[string]struct {
		old  sessionLine
		want int
	}{
		"long, across the seam":  {sessionLine{14, 18, "old", ""}, 2},
		"short, across the seam": {sessionLine{15.93, 16.07, "old", ""}, 2},
		// Neither chunk heard this time, so the line may hold a word of its own.
		"only in the seam": {sessionLine{15.98, 16.02, "old", ""}, 3},
	} {
		current := AssignmentRow{"started_at": partAt(0), "transcript_segments": sessionRows(tc.old)}
		if rows := RebuildSession(current, partAt(0), []SessionSpan{a, b}); len(rows) != tc.want {
			t.Errorf("%s: got %v, want %d lines", name, rows, tc.want)
		}
	}
}

func TestRebuildSessionReplacesItsOwnOverrun(t *testing.T) {
	span := sessionChunk(1, 16, sessionLine{2, 16.3, "a", ""})
	current := AssignmentRow{"started_at": partAt(0), "transcript_segments": []any{}}
	for range 3 {
		rows := RebuildSession(current, partAt(0), []SessionSpan{span})
		if len(rows) != 1 {
			t.Fatalf("republishing repeated the line: %v", rows)
		}
		current["transcript_segments"] = []any{rows[0]}
	}
}
