package conversations

import (
	"bytes"
	"encoding/json"
	"errors"
	"maps"
	"math"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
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

func TestOwnerIdentityDigestMatchesFrozenPython(t *testing.T) {
	t.Parallel()
	startUnknown, endUnknown := 1e-7, 1e-5
	segments := []map[string]any{
		{"id": "owner-\x7f-💬<&", "text": "two\x1cthree\u00a0four", "start": math.Copysign(0, -1), "end": int64(4), "is_user": true, "person_id": "opaque"},
		{"id": "known", "text": "two words", "start": int64(4), "end": 5.5, "person_id": "p-ä", "speaker_word_seconds": 0.75},
		{"text": "", "start": startUnknown, "end": endUnknown, "speaker_word_seconds": -1},
		{"id": "owner-extra", "text": "word", "start": 1e15, "end": 1e16, "is_user": true, "speaker_word_seconds": json.Number("1")},
	}
	// hashlib.sha256(json.dumps(rows, separators=(',', ':'), default=str).encode())
	const normalized = "f877236c9dd4c6f7f89edb421a69ffa957606b5db681e56fbefd5ee8b913bdec"
	const legacy = "d5d514c8db97e64ca1da686114c0a3707ffd0339173d4a7332f0ff09f9ac7321"
	digest, amounts := ownerIdentitySnapshot(segments, "")
	if digest != normalized {
		t.Fatalf("owner identity digest = %s, want %s", digest, normalized)
	}
	want := map[string]any{
		"segments_owner": int64(2), "segment_seconds_owner": 9e15 + 4, "words_owner": int64(4),
		"word_time_segments_owner": int64(1), "word_seconds_owner": int64(1),
		"segments_known_person": int64(1), "segment_seconds_known_person": 1.5, "words_known_person": int64(2),
		"word_time_segments_known_person": int64(1), "word_seconds_known_person": 0.75,
		"segments_unknown": int64(1), "segment_seconds_unknown": endUnknown - startUnknown, "words_unknown": int64(0),
		"word_time_segments_unknown": int64(0), "word_seconds_unknown": int64(0),
	}
	if !maps.Equal(amounts, want) {
		t.Fatalf("owner identity counters = %v, want %v", amounts, want)
	}
	if digest, amounts := ownerIdentitySnapshot(segments, legacy); digest != legacy || len(amounts) != 0 {
		t.Fatalf("legacy observation was counted again: %s, %v", digest, amounts)
	}
}

func TestStageOwnerIdentityCommitsTheStagedTranscriptAndFencesErasure(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	store := Store{Docs: bench.Store, Codec: crypt.New("synthetic conversations test key")}
	ref := Ref{Owner: "fixture-owner", ID: "fixture-conversation"}
	live := queuetest.Guarded(t, ref.Owner, "finalization")
	path, pathErr := docstore.Doc("users", ref.Owner, "conversations", ref.ID)
	if pathErr != nil {
		t.Fatal(pathErr)
	}
	conversation := bench.Raw.Collection("users").Doc(ref.Owner).Collection("conversations").Doc(ref.ID)
	shard := bench.Raw.Collection("owner_identity_availability_local").Doc("13")
	if _, err := conversation.Set(t.Context(), map[string]any{
		"status": "in_progress", "transcript_segments": []map[string]any{
			{"id": "line", "text": "two words", "start": 0, "end": 3, "is_user": true},
		},
	}); err != nil {
		t.Fatal(err)
	}
	updated, encodeErr := store.Codec.ProtectJSON(ref.Owner, []byte(`[{"id":"line","text":"two words","start":0,"end":3,"person_id":"fixture-person"}]`), true)
	if encodeErr != nil {
		t.Fatal(encodeErr)
	}
	aborted := errors.New("abandon the synthetic transaction before commit")
	apply := func(result error) error {
		return store.Docs.Fenced(t.Context(), live, ref.Owner, func(tx *docstore.Tx) error {
			row, err := get(tx, ref, path)
			if err != nil {
				return err
			}
			fields := map[string]any{
				"status": "completed", "transcript_segments": updated, "transcript_segments_compressed": true,
			}
			if err := store.StageOwnerIdentity(tx, ref, fields, row, "local"); err != nil {
				return err
			}
			if err := tx.Update(path, fields); err != nil {
				return err
			}
			return result
		})
	}
	if err := apply(aborted); !errors.Is(err, aborted) {
		t.Fatalf("aborted observation returned %v", err)
	}
	if bench.Exists(t, "owner_identity_availability_local/13") {
		t.Fatal("the aborted conversation write left a shard update")
	}
	for range 2 {
		if err := apply(nil); err != nil {
			t.Fatal(err)
		}
	}
	beforeErasure, sourceErr := conversation.Get(t.Context())
	if sourceErr != nil {
		t.Fatal(sourceErr)
	}
	const digest = "831a1f296ece62bef8b4aa23052236b48fc84ada17c83cfe8e974d79886ec938"
	if got := beforeErasure.Data()[ownerIdentityObservationField]; got != digest {
		t.Fatalf("pre-erasure digest = %v, want %s", got, digest)
	}
	observed, shardErr := shard.Get(t.Context())
	if shardErr != nil {
		t.Fatal(shardErr)
	}
	data := observed.Data()
	if len(data) != 15 || data["segments_known_person"] != int64(1) || data["segment_seconds_known_person"] != float64(3) ||
		data["words_known_person"] != int64(2) || data["segments_owner"] != int64(0) {
		t.Fatalf("unexpected shard at the pre-erasure checkpoint: %v", data)
	}
	bench.Mark(t, ref.Owner, map[string]any{"wipe_status": "running"})
	if _, err := conversation.Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := apply(nil); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("observation after erasure returned %v", err)
	}
	if bench.Exists(t, "users/"+ref.Owner+"/conversations/"+ref.ID) {
		t.Fatal("erased conversation was recreated")
	}
	finalShard, err := shard.Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if !finalShard.UpdateTime.Equal(observed.UpdateTime) || !maps.Equal(finalShard.Data(), data) {
		t.Fatalf("erasure changed the anonymous aggregate: %v", finalShard.Data())
	}
}
