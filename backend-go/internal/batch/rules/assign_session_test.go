package rules

import (
	"maps"
	"reflect"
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

// Notes, translations and names point at old lines, so those stay. Speech the
// conversation never had must still appear, once, however often it is published.
func TestRebuildSessionAddsRecoveredSpeechToAnnotatedConversation(t *testing.T) {
	long := "one two three four five six seven eight nine ten eleven twelve"
	for name, tc := range map[string]struct {
		old, heard []sessionLine
		want       []string
	}{
		"around the old line": {
			[]sessionLine{{5, 7, "hello there", ""}},
			[]sessionLine{{2, 4, "before", ""}, {5, 7, "Hello there.", ""}, {9, 12, "after", ""}},
			[]string{"before", "hello there", "after"},
		},
		"a long line around a short one": {
			[]sessionLine{{5, 7, "three four", ""}}, []sessionLine{{2, 15, long, ""}}, []string{long, "three four"},
		},
		"already said in two lines": {
			[]sessionLine{{2, 5, "hello there", ""}, {5, 8, "my friend", ""}}, []sessionLine{{2, 8, "Hello there, my friend", ""}},
			[]string{"hello there", "my friend"},
		},
		"other words at the same time": {
			[]sessionLine{{5, 7, "hello there", ""}}, []sessionLine{{5, 7, "good morning", ""}}, []string{"good morning", "hello there"},
		},
		"nothing heard": {[]sessionLine{{5, 7, "hello there", ""}}, nil, []string{"hello there"}},
	} {
		for annotation, fields := range map[string]AssignmentRow{
			"notes":       {"apps_results": []any{AssignmentRow{"app_id": "x"}}},
			"translation": {"translation_materializations": AssignmentRow{"es": true}},
			"names":       {"manual_speaker_assignments": AssignmentRow{"segments": AssignmentRow{}, "voices": AssignmentRow{"x": AssignmentRow{"person_id": "p"}}}},
		} {
			t.Run(name+", "+annotation, func(t *testing.T) {
				span := sessionChunk(1, 16, sessionLine{2, 15, "a", ""})
				lines := make([]sessionLine, len(tc.heard))
				for i, line := range tc.heard {
					line.start, line.end, line.scope = line.start-1, line.end-1, span.Scope
					lines[i] = line
				}
				span.Incoming["transcript_segments"] = sessionRows(lines...)
				for _, row := range assignList(span.Incoming["transcript_segments"]) {
					row["id"] = "new " + assignText(row, "text")
				}
				current := maps.Clone(fields)
				current["started_at"], current["transcript_segments"] = partAt(0), sessionRows(tc.old...)
				var first []AssignmentRow
				for pass := range 3 {
					rows := RebuildSession(current, partAt(0), []SessionSpan{span})
					var got []string
					next := make([]any, len(rows))
					for i, row := range rows {
						got = append(got, assignText(row, "text"))
						next[i] = row
					}
					slices.Sort(got)
					want := slices.Sorted(slices.Values(tc.want))
					if !slices.Equal(got, want) {
						t.Fatalf("pass %d: got %v, want %v", pass, got, want)
					}
					if pass == 0 {
						first = rows
					} else if !reflect.DeepEqual(rows, first) {
						t.Fatalf("pass %d changed the lines: %v, want %v", pass, rows, first)
					}
					current["transcript_segments"] = next
				}
			})
		}
	}
}

// Publishing a session again restores speech an earlier version left out.
func TestRebuildSessionRestoresDroppedSpeech(t *testing.T) {
	span := sessionChunk(1, 16, sessionLine{9, 12, "lost", ""})
	kept := sessionRows(sessionLine{5, 7, "old", span.Scope}) // the earlier version moved it to the upload's scope
	current := AssignmentRow{"started_at": partAt(0), "apps_results": []any{"note"}, "transcript_segments": kept}
	rows := RebuildSession(current, partAt(0), []SessionSpan{span})
	if len(rows) != 2 || assignText(rows[0], "text") != "old" || assignText(rows[1], "text") != "lost" {
		t.Fatalf("got %v", rows)
	}
}
