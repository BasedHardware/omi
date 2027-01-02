package synchttp

import (
	"context"
	"encoding/json"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestMixedPieceFingerprint(t *testing.T) {
	origin := time.Unix(400, 0).UTC()
	file := fields{"id": "copy", "started_at": origin, "chunk_timestamps": []any{400.}}
	piece := fields{"recording_id": "c", "audio_file_id": "copy", "start": int64(0), "end": int64(10)}
	row := fields{"id": "c", "started_at": origin, "audio_files": []any{file}, "recording_pieces": []any{piece},
		"v3_recording_ids": []any{"r"}, "external_data": fields{"merge_metadata": fields{"source_details": []any{fields{"speech": "ordinary"}}}}}
	var material any
	p := AudioPorts{Encode: func(v any) ([]byte, error) { material = v; return json.Marshal(v) }}
	for _, grant := range []bool{true, false} {
		want := []any{}
		if grant {
			row["_ordinary_audio"] = [][2]time.Time{{origin, origin.Add(2 * time.Second)}, {origin.Add(4 * time.Second), origin.Add(11 * time.Second)}}
			want = []any{[]any{int64(0), 2.}, []any{4., int64(10)}}
		} else {
			row["_ordinary_audio"] = []any{[]any{origin, origin.Add(10 * time.Second)}}
		}
		var windows playbackWindows
		if _, err := p.pieceFingerprint(t.Context(), apitest.CallForTest(t, "u"), "c", row, &windows); err != nil {
			t.Fatal(err)
		}
		part := heldMap(items(heldMap(material)["parts"])[0])
		if fmt.Sprintf("%#v", part["intervals"]) != fmt.Sprintf("%#v", want) || windows.usable["copy"] != grant {
			t.Fatalf("grant %t: %v", grant, part)
		}
	}
}

func TestPendingSourceFingerprint(t *testing.T) {
	at := time.Unix(400, 0).UTC()
	file := fields{"id": "voice", "started_at": at, "chunk_timestamps": []any{400.}}
	source := fields{"claims": []any{fields{"conversation_id": "card"}}, "audio_files": []any{file},
		"send_blocked_spans": []any{fields{"start": at, "end": at.Add(4 * time.Second)}}}
	piece := fields{"recording_id": "rec", "audio_file_id": "voice", "start": int64(0), "end": int64(10)}
	owner := fields{"id": "card", "started_at": at, "audio_files": []any{fields{"id": "voice", "recording_id": "rec"}}, "recording_pieces": []any{piece}}
	var material any
	p := AudioPorts{
		Row: func(_ context.Context, _ apix.Call, id string, trim bool) (fields, error) {
			if id != "rec" || !trim {
				t.Fatal("missing source check")
			}
			return source, nil
		},
		Encode: func(v any) ([]byte, error) { material = v; return json.Marshal(v) },
		RecordingCuts: func(row fields, card string) ([][2]time.Time, bool) {
			if card != "card" || row["send_blocked_spans"] == nil {
				t.Fatal("lost claimant or pending spans")
			}
			return [][2]time.Time{{at, at.Add(time.Second)}, {at.Add(3 * time.Second), at.Add(4 * time.Second)}}, true
		},
	}
	var windows playbackWindows
	if _, err := p.pieceFingerprint(t.Context(), apitest.CallForTest(t, "u"), "card", owner, &windows); err != nil {
		t.Fatal(err)
	}
	part := heldMap(items(heldMap(material)["parts"])[0])
	want := []any{[]any{1., 3.}, []any{4., int64(10)}}
	if fmt.Sprintf("%#v", part["intervals"]) != fmt.Sprintf("%#v", want) || !windows.usable["voice"] {
		t.Fatalf("part %v", part)
	}
}
