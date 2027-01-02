package playback

import (
	"errors"
	"testing"
	"time"
)

// The rule is Python's conversation_disclosure.withdrawn: any field with a true value.
func TestWithdrawn(t *testing.T) {
	now := time.Now()
	for _, field := range WithdrawalReadFields() {
		for name, tc := range map[string]struct {
			value any
			want  bool
		}{
			"true": {true, true}, "time": {now, true}, "text": {"yes", true}, "count": {int64(1), true},
			"list": {[]any{"a"}, true}, "map": {map[string]any{"at": now}, true},
			"false": {false, false}, "null": {nil, false}, "zero": {int64(0), false}, "zero float": {0.0, false},
			"empty text": {"", false}, "empty list": {[]any{}, false}, "empty map": {map[string]any{}, false},
		} {
			if got := Withdrawn(Doc{field: tc.value}); got != tc.want {
				t.Errorf("%s %s: %v", field, name, got)
			}
		}
	}
	if Withdrawn(nil) || Withdrawn(Doc{"title": "kept"}) {
		t.Error("withdrawn without a field")
	}
}

// A withdrawn recording plays nothing, and a withdrawn conversation plays none of its recordings.
func TestWithdrawnPlaysNothing(t *testing.T) {
	now := time.Unix(1000, 0).UTC()
	file := Doc{"id": "f", "chunk_timestamps": []any{1000.0}, "duration": 10.0, "chunk_spans": []any{Doc{"start": 1000.0, "end": 1010.0}}}
	card := func() Doc {
		return Doc{"id": "c", "audio_files": []any{Doc{"id": "f", "recording_id": "r"}},
			"recording_pieces": []any{Doc{"recording_id": "r", "audio_file_id": "f", "start": 0.0, "end": 10.0}}, "v3_recording_ids": []any{"r"}, "started_at": now, "finished_at": now.Add(10 * time.Second)}
	}
	recording := func() Doc {
		return Doc{"id": "r", "audio_files": []any{file}, "claims": []any{Doc{"conversation_id": "c", "start": now, "end": now.Add(10 * time.Second)}}}
	}
	for name, tc := range map[string]struct {
		value any
		gone  bool
	}{"flag": {true, true}, "stamp": {now, true}, "unset": {false, false}, "null": {nil, false}} {
		owner, source := card(), recording()
		owner["v3_owner_deleted"] = tc.value
		if Active(owner) == tc.gone {
			t.Errorf("%s: owner active", name)
		}
		if snapshot, err := Snapshot("c", owner, map[string]Doc{"r": source}, nil); tc.gone != errors.Is(err, ErrDeleted) {
			t.Errorf("%s owner: %+v %v", name, snapshot, err)
		}
		owner, source["v3_owner_deleted"] = card(), tc.value
		if snapshot, err := Snapshot("c", owner, map[string]Doc{"r": source}, nil); err != nil || tc.gone != (len(snapshot.Parts) == 0) {
			t.Errorf("%s recording: %+v %v", name, snapshot, err)
		}
	}
}
