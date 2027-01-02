package playback

import (
	"bytes"
	"encoding/json"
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
	p, err := Snapshot("c", owner, nil, nil)
	if err != nil || len(p.Parts) != 0 {
		t.Fatal(p, err)
	}
	piece := Doc{"recording_id": "c", "audio_file_id": "f", "start": 0.125, "end": 0.25}
	owner["recording_pieces"] = []any{piece}
	p, err = Snapshot("c", owner, nil, nil)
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
	if _, e := Snapshot("c", owner, nil, nil); !errors.Is(e, ErrInvalid) {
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
	if _, valid := RecordingCuts(Doc{"deleted_spans": []any{Doc{}}}, "c"); valid {
		t.Fatal("missing cut bounds accepted")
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
		if p, err := Snapshot("c", owner, nil, nil); !errors.Is(err, ErrDeleted) || len(p.Parts) != 0 {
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

func TestMixedTargetWindows(t *testing.T) {
	base := time.Unix(1000, 0).UTC()
	file := Doc{"id": "copy", "started_at": base, "chunk_timestamps": []any{1000.}}
	recFile := Doc{"id": "voice", "started_at": base, "chunk_timestamps": []any{1000.}}
	rec := Doc{"claims": []any{Doc{"conversation_id": "c"}}, "audio_files": []any{recFile}}
	owner := Doc{"id": "c", "started_at": base, "v3_recording_ids": []any{"r"},
		"external_data":    Doc{"merge_metadata": Doc{"source_details": []any{Doc{"speech": "ordinary"}}}},
		"audio_files":      []any{file, Doc{"id": "voice", "recording_id": "r"}},
		"deleted_spans":    []any{Doc{"start": base.Add(2 * time.Second), "end": base.Add(3 * time.Second)}},
		"recording_pieces": []any{Doc{"recording_id": "c", "audio_file_id": "copy", "start": int64(0), "end": int64(10)}, Doc{"recording_id": "r", "audio_file_id": "voice", "start": 5., "end": 10.}}}
	granted := [][2]time.Time{{base.Add(time.Second), base.Add(4 * time.Second)}}
	plan, err := Snapshot("c", owner, map[string]Doc{"r": rec}, granted)
	if err != nil || len(plan.Parts) != 2 || !slices.Equal(plan.Parts[0].Windows, []Interval{{1, 2}, {3, 4}}) || !slices.Equal(plan.Parts[1].Windows, []Interval{{5, 10}}) {
		t.Fatal(plan, err)
	}
	denied, err := Snapshot("c", owner, map[string]Doc{"r": rec}, nil)
	if err != nil || len(denied.Parts) != 1 || denied.Parts[0].Recording != "r" {
		t.Fatal(denied, err)
	}
	encode := func(value any) string {
		data, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		return string(data)
	}
	if encode(plan.Scope) != encode(denied.Scope) || encode(plan.Material) == encode(denied.Material) {
		t.Fatal("clipping must affect the artifact, not readiness")
	}
}

func TestPendingRecordingWindows(t *testing.T) {
	at := time.Unix(1000, 0).UTC()
	span := func(a, b int) Doc {
		return Doc{"start": at.Add(time.Duration(a) * time.Second), "end": at.Add(time.Duration(b) * time.Second)}
	}
	file := Doc{"id": "voice", "started_at": at, "chunk_timestamps": []any{1000.}}
	owner := Doc{"started_at": at, "audio_files": []any{Doc{"id": "voice", "recording_id": "rec"}},
		"recording_pieces": []any{Doc{"recording_id": "rec", "audio_file_id": "voice", "start": 0., "end": 10.}}}
	for _, tc := range []struct {
		name    string
		claim   Doc
		applied bool
		want    []Interval
	}{
		{"live claim", span(0, 10), false, []Interval{{0, 10}}},
		{"applied wins", span(0, 10), true, []Interval{{1, 10}}},
		{"partial protection", span(1, 3), false, []Interval{{1, 3}, {4, 10}}},
		{"unprotected", span(5, 10), false, []Interval{{4, 10}}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			tc.claim["conversation_id"] = "card"
			other := span(0, 10)
			other["conversation_id"] = "other"
			rec := Doc{"claims": []any{tc.claim, other}, "audio_files": []any{file}, "send_blocked_spans": []any{span(0, 4)}}
			if tc.applied {
				rec["deleted_spans"] = []any{span(0, 1)}
			}
			plan, err := Snapshot("card", owner, map[string]Doc{"rec": rec}, nil)
			if err != nil || len(plan.Parts) != 1 || !slices.Equal(plan.Parts[0].Windows, tc.want) {
				t.Errorf("parts %v err %v", plan.Parts, err)
			}
		})
	}
}

func TestRecordingCutBounds(t *testing.T) {
	at := time.Unix(1000, 0).UTC()
	point := Doc{"start": at, "end": at}
	cuts, valid := RecordingCuts(Doc{"send_blocked_spans": []any{point}}, "card")
	if !valid || !slices.Equal(cuts, [][2]time.Time{{at, at.Add(time.Microsecond)}}) {
		t.Fatal("point cut", cuts)
	}
	for _, row := range []Doc{
		{"send_blocked_spans": nil},
		{"send_blocked_spans": []any{Doc{"start": at, "end": at.Add(-time.Second)}}},
		{"send_blocked_spans": []any{Doc{"start": at}}},
		{"deleted_spans": []any{point}},
	} {
		if _, ok := RecordingCuts(row, "card"); ok {
			t.Fatal("malformed cuts accepted", row)
		}
	}
}

func TestTinyWindowNeverFailsTheFile(t *testing.T) {
	file := Doc{"id": "f", "chunk_timestamps": []any{1.0}}
	second := make([]byte, 32000)
	for size := 2; size <= 16; size += 2 {
		for name, part := range map[string]Part{
			"window": {File: file, Windows: []Interval{{0, 0.25}, {0.5, 0.5 + (float64(size)+1)/32000}, {0.75, 1}}},
			"file":   {File: file},
		} {
			var out Timeline
			if name == "window" {
				if err := out.Append(part, second); err != nil {
					t.Fatal(size, err)
				}
			} else {
				for _, data := range [][]byte{second[:8000], second[:size], second[:8000]} {
					if err := out.Append(part, data); err != nil {
						t.Fatal(size, err)
					}
				}
			}
			spans, bytes := 2, 16000
			if size == 16 { // The shortest slice with a representable length.
				spans, bytes = 3, 16016
			}
			if len(out.Spans) != spans || len(out.PCM) != bytes {
				t.Fatalf("%s %d: %d spans, %d bytes", name, size, len(out.Spans), len(out.PCM))
			}
			for _, s := range out.Spans {
				if s.Length <= 0 {
					t.Fatal("span that no manifest reader accepts", s)
				}
			}
		}
	}
}

func TestTinySliceAfterAFullTimeline(t *testing.T) {
	part := Part{File: Doc{"id": "f", "chunk_timestamps": []any{1.0}}}
	out := Timeline{PCM: make([]byte, Limit)}
	for size := 2; size <= 14; size += 2 {
		if err := out.Append(part, make([]byte, size)); err != nil || len(out.PCM) != Limit || len(out.Spans) != 0 {
			t.Fatal(size, len(out.PCM), out.Spans, err)
		}
	}
	if err := out.Append(part, make([]byte, 16)); !errors.Is(err, ErrInvalid) {
		t.Fatal("limit no longer bounds retained audio", err)
	}
}

func TestCoversEveryPartAndWindow(t *testing.T) {
	plan := Plan{Parts: []Part{{File: Doc{"id": "a"}, Wall: 1}, {File: Doc{"id": "b"}, Wall: 10, Windows: []Interval{{0, 1}, {2, 2.0003}, {3, 4}}}}}
	full := []Span{{File: "a", Wall: 1, Length: 1}, {File: "b", Wall: 10, Length: 1}, {File: "b", Wall: 13, Length: 1}}
	if !plan.Covers(full) {
		t.Fatal("complete manifest refused")
	}
	for i := range full {
		if plan.Covers(slices.Delete(slices.Clone(full), i, i+1)) {
			t.Fatal("accepted a manifest without", full[i])
		}
	}
}
