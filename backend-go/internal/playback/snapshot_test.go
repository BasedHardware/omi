package playback

import (
	"bytes"
	"errors"
	"slices"
	"testing"
	"time"
)

func TestWindows(t *testing.T) {
	got := SubtractSpans(0, 10, []Interval{{5, 6}, {1, 3}, {2, 4}, {-2, 0}, {7, 20}})
	if !slices.Equal(got, []Interval{{0, 1}, {4, 5}, {6, 7}}) {
		t.Fatal(got)
	}
	if len(SubtractSpans(1, 4, []Interval{{0, 5}})) != 0 {
		t.Fatal("fully deleted")
	}
	owner := Doc{"id": "c", "started_at": "2026-01-01T00:00:00Z", "recording_pieces": []any{}, "audio_files": []any{Doc{"id": "f", "chunk_timestamps": []any{1.0}}}}
	p, err := Snapshot("c", owner, nil)
	if err != nil || len(p.Parts) != 0 {
		t.Fatal(p, err)
	}
	piece := Doc{"recording_id": "c", "audio_file_id": "f", "start": 0.125, "end": 0.25}
	owner["recording_pieces"] = []any{piece}
	p, err = Snapshot("c", owner, nil)
	if err != nil || len(p.Parts) != 1 {
		t.Fatal(p, err)
	}
	var out Timeline
	if e := out.Append(p.Parts[0], make([]byte, 7998)); !errors.Is(e, ErrPending) {
		t.Fatal(e)
	}
	if e := out.Append(p.Parts[0], make([]byte, 8000)); e != nil || len(out.PCM) != 4000 {
		t.Fatal(e)
	}
	piece["start"] = -1.0
	if _, e := Snapshot("c", owner, nil); !errors.Is(e, ErrInvalid) {
		t.Fatal(e)
	}
}

func TestAWindowEndsInAFileJoinedWithoutATinyGap(t *testing.T) {
	first, second := make([]byte, 8000), make([]byte, 8000)
	pcm, cursor, err := Join(nil, first, 1, 1, true)
	if err != nil {
		t.Fatal(err)
	}
	pcm, _, err = Join(pcm, second, cursor, cursor+0.0006, true)
	if err != nil || len(pcm) != 16000 {
		t.Fatal(len(pcm), err)
	}
	file := Doc{"id": "f", "chunk_timestamps": []any{1.0, 1.2506}}
	for right, want := range map[float64]error{0.5006: nil, 0.5026: ErrPending} {
		var out Timeline
		part := Part{File: file, Windows: []Interval{{0, right}}}
		if err := out.Append(part, pcm); !errors.Is(err, want) || (want == nil && len(out.PCM) != len(pcm)) {
			t.Fatal(right, len(out.PCM), err)
		}
	}
}

func TestPrivacy(t *testing.T) {
	owner := Doc{}
	alias := Doc{"recording_id": "r", "recording_file_id": "f", "id": "alias"}
	rec := Doc{"recording": true, "claims": []any{Doc{"conversation_id": "c"}}, "audio_files": []any{Doc{"id": "f"}}}
	records := map[string]Doc{"r": rec}
	if file, _ := Resolve("c", owner, alias, records); file["id"] != "f" {
		t.Fatal(file)
	}
	for _, d := range []Doc{owner, rec} {
		for _, field := range []string{"deleted", "is_locked"} {
			d[field] = true
			if file, _ := Resolve("c", owner, alias, records); file != nil {
				t.Fatal(field)
			}
			delete(d, field)
		}
	}
	if file, _ := Resolve("other", owner, alias, records); file != nil {
		t.Fatal("foreign claim")
	}
	if _, e := cuts(Doc{"deleted_spans": []any{Doc{}}}, time.Time{}); !errors.Is(e, ErrInvalid) {
		t.Fatal(e)
	}
}

func TestNamesDeletedLines(t *testing.T) {
	at := time.Unix(1_700_000_000, 0)
	for name, c := range map[string]struct {
		mark any
		want bool
	}{
		"nothing":          {nil, false},
		"no list":          {Doc{"ids": []any{"line"}}, false},
		"no mark":          {[]any{"line"}, false},
		"a line":           {[]any{Doc{}, Doc{"ids": []any{nil, "line"}}}, true},
		"no line id":       {[]any{Doc{"ids": []any{"", "a/b", 7}}}, false},
		"a time":           {[]any{Doc{"conversation_id": "c", "start": at, "end": at.Add(1)}}, true},
		"whose time":       {[]any{Doc{"start": at, "end": at.Add(1)}}, false},
		"an invalid id":    {[]any{Doc{"conversation_id": "a/b", "start": at, "end": at.Add(1)}}, false},
		"no length":        {[]any{Doc{"conversation_id": "c", "start": at, "end": at}}, false},
		"the wrong way":    {[]any{Doc{"conversation_id": "c", "start": at.Add(1), "end": at}}, false},
		"a time in text":   {[]any{Doc{"conversation_id": "c", "start": "2026-01-01T00:00:00Z", "end": at}}, false},
		"a time in number": {[]any{Doc{"conversation_id": "c", "start": 1.0, "end": 2.0}}, false},
	} {
		if got := NamesDeletedLines(Doc{Unmarked: c.mark}); got != c.want {
			t.Errorf("%s: %t", name, got)
		}
	}
}

func TestClockAndOverlap(t *testing.T) {
	files := []Doc{{"id": "late", "chunk_timestamps": []any{400.0}}, {"id": "first", "chunk_timestamps": []any{200.0}, "playback_start": 100.0}}
	plan, e := Legacy("c", files, nil)
	if e != nil || plan.Parts[0].Wall != 0 || plan.Parts[1].Wall != 300 {
		t.Fatal(plan, e)
	}
	data := bytes.Repeat([]byte{42}, 32000)
	merged, cursor, e := Join(nil, data, 0, 0.5, true)
	if e != nil || cursor != 1.5 || len(merged) != 48000 || merged[15999] != 0 || merged[16000] != 42 {
		t.Fatal(cursor, len(merged), e)
	}
	merged, cursor, e = Join(merged, data, cursor, 1, true)
	if e != nil || cursor != 2 || len(merged) != 64000 {
		t.Fatal(cursor, len(merged), e)
	}
	if _, _, e = Join(nil, data, 0, 1e10, false); !errors.Is(e, ErrInvalid) {
		t.Fatal(e)
	}
}

func TestQuarantineSnapshot(t *testing.T) {
	for key, value := range map[string]any{"pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"} {
		owner := Doc{"started_at": "2026-01-01T00:00:00Z", key: value}
		if p, err := Snapshot("c", owner, nil); !errors.Is(err, ErrDeleted) || len(p.Parts) != 0 {
			t.Errorf("%s: %v %v", key, p, err)
		}
		alias := Doc{"id": "f", "recording_id": "r"}
		r := Doc{"recording": true, "claims": []any{Doc{"conversation_id": "c"}}, "audio_files": []any{Doc{"id": "f"}}}
		recordings := map[string]Doc{"r": r}
		if file, _ := Resolve("c", Doc{}, alias, recordings); file == nil {
			t.Fatal("valid claim rejected")
		}
		r[key] = value
		if file, source := Resolve("c", Doc{}, alias, recordings); file != nil || source != nil {
			t.Errorf("%s: nested recording resolved", key)
		}
	}
}
