package rules

import (
	"fmt"
	"maps"
	"math/rand/v2"
	"slices"
	"strings"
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
					for _, field := range assignSpeakerFields() {
						if _, ok := row[field]; !ok {
							row[field] = nil // a built line has every field
						}
					}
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
					} else if !slices.EqualFunc(rows, first, func(a, b AssignmentRow) bool { return assignEqual(a, b) }) {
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

// An owner's text correction names its line by position.
func TestRebuildSessionKeepsCorrectedLinesInPlace(t *testing.T) {
	for name, heard := range map[string][]sessionLine{
		"with old lines covered": {{1, 2, "before", ""}, {4, 6, "middle", ""}, {9, 12, "after", ""}},
		"with none covered":      {{0, 1, "before", ""}},
	} {
		t.Run(name, func(t *testing.T) {
			end := heard[len(heard)-1].end
			span := sessionChunk(0, end, heard[0])
			for i := range heard {
				heard[i].scope = span.Scope
			}
			span.Incoming["transcript_segments"] = sessionRows(heard...)
			current := AssignmentRow{
				"started_at": partAt(0), "has_transcript_corrections": true,
				"transcript_segments": sessionRows(sessionLine{2, 3, "first", ""}, sessionLine{7, 8, "second", ""}),
			}
			for pass := range 3 {
				rows := RebuildSession(current, partAt(0), []SessionSpan{span})
				if len(rows) != 2+len(heard) {
					t.Fatalf("pass %d: got %v", pass, rows)
				}
				next := make([]any, len(rows))
				for i, want := range append([]sessionLine{{2, 3, "first", ""}, {7, 8, "second", ""}}, heard...) {
					if assignText(rows[i], "text") != want.text || assignNumber(rows[i], "start") != want.start {
						t.Fatalf("pass %d: line %d = %v, want %v", pass, i, rows[i], want)
					}
					next[i] = rows[i]
				}
				current["transcript_segments"] = next
			}
		})
	}
}

// Placing spans through the index must give what checking every line against every span gives.
func TestRebuildSessionIndexMatchesCheckingEveryLine(t *testing.T) {
	slow := func(current AssignmentRow, origin time.Time, spans []SessionSpan) []AssignmentRow {
		at := assignmentTimestamp(origin)
		segments := assignList(current["transcript_segments"])
		allocator, receipt, cover := newAssignmentSpeakers(segments), AssignmentRow{}, sessionCover(spans)
		for _, span := range spans {
			var retained, covered []AssignmentRow
			for _, line := range segments {
				source := assignText(line, "speaker_id_scope")
				start, end := assignNumber(line, "start")+at, assignNumber(line, "end")+at
				mid := (start + end) / 2
				if source == span.Scope || !strings.HasPrefix(source, "final:batch:") && start < span.End && end > span.Start &&
					mid >= span.Start-sessionSeam && mid < span.End+sessionSeam &&
					slices.ContainsFunc(cover, func(c assignmentRange) bool { return start >= c.start && end <= c.end }) {
					covered = append(covered, line)
				} else {
					retained = append(retained, line)
				}
			}
			replacement := assignPlaceRecord(span.Incoming, nil, false, at, allocator)
			if len(covered) != 0 && assignProtectedRecord(current, covered, receipt) {
				replacement = sessionKeepAnnotated(span.Incoming, covered, replacement, receipt, allocator)
			}
			segments = slices.Concat(retained, replacement)
		}
		slices.SortStableFunc(segments, assignRecordOrder)
		return assignApplyManual(segments, receipt)
	}
	random := rand.New(rand.NewPCG(1, 2))
	for run := range 300 {
		var old []sessionLine
		for i := range random.IntN(20) {
			start := float64(random.IntN(400)) / 4
			scope := []string{"", "sync:x", "final:batch:gone"}[random.IntN(3)]
			old = append(old, sessionLine{start, start + float64(random.IntN(30))/4, fmt.Sprintf("old line %d", i), scope})
		}
		current := AssignmentRow{"started_at": partAt(0), "transcript_segments": sessionRows(old...), "apps_results": run%2 == 0}
		var spans []SessionSpan
		for at := 0.0; at < 100; at += 10 + float64(random.IntN(3))*.05 {
			if random.IntN(4) == 0 {
				continue // A piece without a result yet leaves a gap.
			}
			spans = append(spans, sessionChunk(at, at+10, sessionLine{at + 1, at + 7 + float64(random.IntN(5)), fmt.Sprintf("heard at %v", at), ""}))
		}
		for range 2 { // The second pass replays the results over its own output.
			got, want := RebuildSession(current, partAt(0), spans), slow(current, partAt(0), spans)
			if !slices.EqualFunc(got, want, maps.Equal) {
				t.Fatalf("run %d: got %v, want %v", run, got, want)
			}
			next := make([]any, len(got))
			for i := range got {
				next[i] = got[i]
			}
			current["transcript_segments"] = next
		}
	}
}

func TestRebuildSessionKeepsFallbackScope(t *testing.T) {
	incoming, err := BuildAssignmentIncoming(AssignmentBuildInput{
		Media: AssignmentMedia{SegmentID: "a", Duration: 2, AudioSeconds: 2, RecoveryVersion: 1,
			Words: []AssignmentWord{{Text: "first", Start: 1, End: 1.5, Speaker: "SPEAKER_00"}}},
		AuthoritativeLabels: true, VendorTurns: true, UUIDv5URL: func(s string) string { return s },
	})
	if err != nil {
		t.Fatal(err)
	}
	spans := []SessionSpan{
		{Start: 0, End: 2, Scope: "final:batch:a", Incoming: incoming},
		sessionChunk(1, 3, sessionLine{2, 3, "second", ""}),
	}
	current := AssignmentRow{"started_at": partAt(0)}
	for range 2 {
		rows := RebuildSession(current, partAt(0), spans)
		if len(rows) != 2 || rows[0]["text"] != "First" || rows[0]["speaker_id_scope"] != "sync:a" || rows[1]["text"] != "second" {
			t.Fatalf("overlapping upload lost speech: %v", rows)
		}
		current["transcript_segments"] = rows
	}
}
