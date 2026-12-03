package conversations

import (
	"bytes"
	"encoding/json"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestCaptureSyncSpeakersPreservesBatchAuthorityAndWithdrawsConflictingSyncClaims(t *testing.T) {
	t.Parallel()
	store := Store{Clock: clock.Fixed{T: time.Unix(1, 0)}, Codec: crypt.New("synthetic conversations test key")}
	ref := Ref{Owner: "fixture-owner", ID: "fixture-conversation"}
	batch := map[string]any{
		"text": "batch", "speaker_id": 0, "speaker_id_scope": "final:batch:unit",
		"speaker_match_source": "batch_pyannote", "start": 0, "end": 12,
	}
	first := map[string]any{
		"text": "first", "speaker_id": 1, "speaker_id_scope": "sync:one", "is_user": true,
		"speaker_match_source": "sync_embedding", "start": 12, "end": 24,
	}
	second := map[string]any{
		"text": "second", "speaker_id": 2, "speaker_id_scope": "sync:two", "is_user": true,
		"speaker_match_source": "sync_embedding", "start": 24, "end": 36,
	}
	row := map[string]any{"data_protection_level": "standard", "transcript_segments": []any{batch, first}}
	fields := map[string]any{}
	if err := store.stageSyncSpeakers(ref, fields, row); err != nil || len(fields) != 0 {
		t.Fatalf("a single sync claim changed batch resolution: %v, %v", fields, err)
	}

	row["transcript_segments"] = []any{batch, first, second}
	if err := store.stageSyncSpeakers(ref, fields, row); err != nil {
		t.Fatal(err)
	}
	if resolution := field[map[string]any](fields, "speaker_resolution"); resolution["status"] != "unavailable" {
		t.Fatalf("mixed scopes require unavailable resolution: %v", resolution)
	}
	raw, err := store.decodeTranscript(ref.Owner, fields["transcript_segments"], true)
	if err != nil {
		t.Fatal(err)
	}
	if original, err := json.Marshal(batch); err != nil || !bytes.Equal(raw[0], original) {
		t.Fatalf("batch segment changed: %s, %v", raw[0], err)
	}
	for _, part := range raw[1:] {
		var doc map[string]any
		if err := json.Unmarshal(part, &doc); err != nil {
			t.Fatal(err)
		}
		if doc["is_user"] != false || doc["speaker_identity_status"] != "ambiguous" {
			t.Fatalf("conflicting automatic owner retained: %v", doc)
		}
	}
}

func TestCaptureSyncSpeakersWithdrawsConflictingAutomaticOwners(t *testing.T) {
	t.Parallel()
	store := Store{
		Codec: crypt.New("synthetic conversations test key"),
		Clock: clock.Fixed{T: time.Unix(1, 0)},
	}
	ref := Ref{Owner: "fixture-owner", ID: "fixture-conversation"}
	first := map[string]any{"reason": "private_cloud_disabled", "status": "capture"}
	segments := []any{
		map[string]any{"text": "speech", "speaker_id": 1, "speaker_id_scope": "sync:a", "is_user": true,
			"speaker_match_source": "sync_embedding", "start": 0, "end": 12},
		map[string]any{"text": "speech", "speaker_id": 2, "speaker_id_scope": "sync:b", "is_user": true,
			"speaker_match_source": "sync_embedding", "start": 12, "end": 24},
		map[string]any{"text": "speech", "speaker_id": 1, "speaker_id_scope": "sync:a", "is_user": true,
			"speaker_label_source": "manual", "start": 24, "end": 25},
		map[string]any{"text": "speech", "speaker_id": 2, "speaker_id_scope": "sync:b", "is_user": true,
			"speaker_match_source": "sync_embedding", "start": 25, "end": 25},
	}
	row := map[string]any{
		"data_protection_level": "enhanced", "transcript_segments": segments,
		syncResolverField: map[string]any{"first_resolver": first, "live": []any{map[string]any{"socket": "live-socket"}}},
	}
	fields := map[string]any{}
	if err := store.stageSyncSpeakers(ref, fields, row); err != nil {
		t.Fatal(err)
	}
	resolution := field[map[string]any](fields, "speaker_resolution")
	if resolution["status"] != "unavailable" || resolution["version"] != 2 || len(field[[]int](resolution, "participant_speaker_ids")) != 0 {
		t.Fatalf("unexpected resolution: %v", resolution)
	}
	raw, err := store.decodeTranscript(ref.Owner, fields["transcript_segments"], true)
	if err != nil {
		t.Fatal(err)
	}
	for i, want := range []string{"ambiguous", "ambiguous", "user", "user"} {
		var doc map[string]any
		if err := json.Unmarshal(raw[i], &doc); err != nil {
			t.Fatal(err)
		}
		if doc["speaker_identity_status"] != want || doc["is_user"] != (want == "user") {
			t.Fatalf("identity %d: %v", i, doc)
		}
	}
	diagnostics := field[map[string]any](fields, syncResolverField)
	if field[map[string]any](diagnostics, "first_resolver")["status"] != "capture" ||
		field[map[string]any](diagnostics, "current_resolver")["socket"] != "live-socket" ||
		field[map[string]any](diagnostics, "current_resolver")["status"] != "unavailable" {
		t.Fatalf("unexpected diagnostics: %v", diagnostics)
	}
}

func TestCaptureSyncSpeakersCountsOnlySignificantVoicesAndRecordsEmptyExit(t *testing.T) {
	t.Parallel()
	store := Store{Clock: clock.Fixed{T: time.Unix(1, 0)}, Codec: crypt.New("synthetic conversations test key")}
	row := map[string]any{"data_protection_level": "standard", "transcript_segments": []any{
		map[string]any{"text": "speech", "speaker": "SPEAKER_02", "start": 0, "end": 10, "speaker_identity_status": "unknown"},
		map[string]any{"text": "speech", "speaker_id": 99, "start": 10, "end": 22, "speaker_identity_status": "unknown"},
		map[string]any{"text": "speech", "speaker_id": 1, "start": 22, "end": 24, "speaker_identity_status": "unknown"},
	}}
	fields := map[string]any{}
	ref := Ref{Owner: "fixture-owner", ID: "fixture-conversation"}
	if err := store.stageSyncSpeakers(ref, fields, row); err != nil {
		t.Fatal(err)
	}
	resolution := field[map[string]any](fields, "speaker_resolution")
	participants := field[[]int](resolution, "participant_speaker_ids")
	if resolution["status"] != "capture" || len(participants) != 1 || participants[0] != 2 {
		t.Fatalf("unexpected capture resolution: %v", resolution)
	}
	if _, changed := fields["transcript_segments"]; changed {
		t.Fatal("already canonical transcript was rewritten")
	}
	clear(fields)
	if err := store.stageSyncSpeakers(ref, fields, nil); err != nil {
		t.Fatal(err)
	}
	current := field[map[string]any](field[map[string]any](fields, syncResolverField), "current_resolver")
	if fields["speaker_resolution"] != nil || current["reason"] != "empty_transcript" || current["status"] != "absent" {
		t.Fatalf("unexpected empty resolver outcome: %v", fields)
	}
}
