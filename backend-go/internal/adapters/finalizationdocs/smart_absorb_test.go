package finalizationdocs

import (
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestF22AbsorbReplayFencesOldEpochAndAppendsOnce(t *testing.T) {
	t.Parallel()
	store, bench, g, claim := admitted(t)
	beginClaim(t, store, g, claim)
	plan := seedAbsorbPair(t, store, bench, claim)
	targetPath := benchPath(finalization.Ref{Owner: claim.Intent.Ref.Owner, ID: plan.SurvivorID})
	result, err := store.Absorb(t.Context(), g, claim, plan)
	if err != nil || result.AlreadyApplied {
		t.Fatalf("absorb: %+v %v", result, err)
	}
	if refreshErr := store.ClaimRefresh(t.Context(), g, claim, result); refreshErr != nil {
		t.Fatal(refreshErr)
	}
	later := claim
	later.Epoch++
	beginClaim(t, store, g, later)
	if _, oldErr := store.Absorb(t.Context(), g, claim, plan); !errors.Is(oldErr, queue.ErrLease) {
		t.Fatalf("old claim resumed cleanup: %v", oldErr)
	}
	replay, err := store.Absorb(t.Context(), g, later, plan)
	if err != nil || !replay.AlreadyApplied {
		t.Fatalf("replay: %+v %v", replay, err)
	}
	if stale := store.CheckpointRefresh(t.Context(), g, claim, result); !errors.Is(stale, queue.ErrLease) {
		t.Fatalf("old refresh: %v", stale)
	}
	if refreshErr := store.ClaimRefresh(t.Context(), g, later, result); refreshErr != nil {
		t.Fatal(refreshErr)
	}
	if refreshErr := store.CheckpointRefresh(t.Context(), g, later, result); refreshErr != nil {
		t.Fatal(refreshErr)
	}
	speech := field[[]any](read(t, bench, targetPath), "transcript_segments")
	if len(speech) != 2 || read(t, bench, conversationPath)["sync_merged_into"] != "survivor" {
		t.Fatal("retry duplicated the fragment or discarded the redirect")
	}
}

func seedAbsorbPair(t *testing.T, store Store, bench docstoretest.Bench, claim finalization.Claim) finalization.SmartAbsorbPlan {
	t.Helper()
	now := store.Clock.Now()
	targetPath := benchPath(finalization.Ref{Owner: claim.Intent.Ref.Owner, ID: "survivor"})
	row := read(t, bench, conversationPath)
	row["status"], row["source"], row["data_protection_level"], row["client_device_id"] = "completed", "omi", "standard", "device"
	row["started_at"], row["finished_at"], row["created_at"] = now.Add(-90*time.Second), now, now.Add(-90*time.Second)
	row["transcript_segments"] = []document{{"text": "donor words", "start": 1.0, "end": 2.0}}
	put(t, bench, conversationPath, row)
	put(t, bench, targetPath, document{"status": "completed", "source": "omi", "data_protection_level": "standard", "client_device_id": "device",
		"started_at": now.Add(-180 * time.Second), "finished_at": now.Add(-90 * time.Second),
		"transcript_segments": []document{{"text": "survivor words", "start": 1.0, "end": 2.0}}})
	donor, err := bench.Raw.Doc(conversationPath).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	target, err := bench.Raw.Doc(targetPath).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return finalization.SmartAbsorbPlan{SurvivorID: "survivor", DonorWritten: donor.UpdateTime, SurvivorWritten: target.UpdateTime}
}

func TestF22DeletedDonorCannotReplay(t *testing.T) {
	t.Parallel()
	store, bench, g, claim := admitted(t)
	beginClaim(t, store, g, claim)
	plan := seedAbsorbPair(t, store, bench, claim)
	donor := claim.Intent.Ref
	result, err := store.Absorb(t.Context(), g, claim, plan)
	if err != nil {
		t.Fatal(err)
	}
	putDeleteIntent(t, bench, donor)
	if _, err := store.Absorb(t.Context(), g, claim, plan); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("absorb replay accepted a deleted donor: %v", err)
	}
	if err := store.ClaimRefresh(t.Context(), g, claim, result); !errors.Is(err, finalization.ErrStale) {
		t.Fatalf("a deleted donor started refresh: %v", err)
	}
}

func TestAbsorbRefusesSeparateOriginal(t *testing.T) {
	t.Parallel()
	store, bench, g, claim := admitted(t)
	beginClaim(t, store, g, claim)
	seedAbsorbPair(t, store, bench, claim)
	row := read(t, bench, conversationPath)
	if !absorbPairRow(row) {
		t.Fatal("fixture donor is not absorbable")
	}
	for _, mark := range []string{"record_wal_original_v1", "record_wal_device_original_v1"} {
		held := maps.Clone(row)
		held[mark] = int64(1)
		if absorbPairRow(held) {
			t.Errorf("absorbed a conversation marked %s", mark)
		}
	}
}

func TestAbsorbPreservesConversationBoundaries(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name          string
		target, donor document
	}{
		{"v3 donor", nil, document{"v3_derived": true}},
		{"v3 survivor", document{"v3_derived": true}, nil},
		{"withdrawn donor", nil, document{"v3_owner_deleted": true}},
		{"withdrawn survivor", document{"v3_owner_deleted": time.Now()}, nil},
		{"erased donor", nil, document{"v3_text_erased": true}},
		{"recording donor", nil, document{"recording": true}},
		{"recording survivor", document{"recording": true}, nil},
		{"explicit stop", document{"relevance_decision": document{"trigger": "client_finalize"}}, nil},
		{"different estimated runs", document{"sync_clock_run": "a"}, document{"sync_clock_run": "b"}},
		{"estimated and device time", nil, document{"sync_clock_run": "a"}},
		{"named donor", nil, document{"manual_speaker_assignments": document{"speakers": document{"0": document{"person_id": "chosen"}}}}},
		{"named survivor", document{"manual_speaker_assignments": document{"0": "self"}}, nil},
		{"grouped donor", nil, document{"capture_group": document{"id": "group"}}},
		{"grouped survivor", document{"capture_group": document{"id": "group"}}, nil},
		{"duplicate donor", nil, document{"external_data": document{"duplicate_capture_of": "other"}}},
		{"duplicate survivor", document{"external_data": document{"duplicate_capture_of": "other"}}, nil},
		{"donor with a removed part", nil, document{"deleted_spans": []any{document{"start": 1.0, "end": 2.0}}}},
		{"survivor with a removed part", document{"deleted_spans": []any{document{"start": 1.0, "end": 2.0}}}, nil},
		{"donor with a waiting cut", nil, document{"send_blocked_spans": []any{document{"start": 1.0, "end": 2.0}}}},
		{"survivor with a waiting cut", document{"send_blocked_spans": []any{document{"start": 1.0, "end": 2.0}}}, nil},
		{"unreadable removed parts", nil, document{"deleted_spans": "damaged"}},
		{"wrong removed parts type", document{"send_blocked_spans": document{}}, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			store, bench, g, claim := admitted(t)
			beginClaim(t, store, g, claim)
			pair := seedAbsorbPair(t, store, bench, claim)
			survivor := finalization.Ref{Owner: claim.Intent.Ref.Owner, ID: pair.SurvivorID}
			path := benchPath(survivor)
			for where, fields := range map[string]document{path: tc.target, conversationPath: tc.donor} {
				row := read(t, bench, where)
				maps.Copy(row, fields)
				put(t, bench, where, row)
			}
			plan := readAbsorbPlan(t, bench, claim.Intent.Ref, survivor, 0)
			if _, err := store.Absorb(t.Context(), g, claim, plan); !errors.Is(err, finalization.ErrStale) {
				t.Errorf("expected stale plan, got %v", err)
			}
			if read(t, bench, conversationPath)["deleted"] == true || read(t, bench, path)["smart_merge"] != nil {
				t.Fatal("merged across a protected boundary")
			}
		})
	}
}

func TestAbsorbAllowsEmptyCutLists(t *testing.T) {
	t.Parallel()
	store, bench, g, claim := admitted(t)
	beginClaim(t, store, g, claim)
	pair := seedAbsorbPair(t, store, bench, claim)
	survivor := finalization.Ref{Owner: claim.Intent.Ref.Owner, ID: pair.SurvivorID}
	for _, where := range []string{benchPath(survivor), conversationPath} {
		row := read(t, bench, where)
		row["deleted_spans"], row["send_blocked_spans"] = []any{}, nil
		put(t, bench, where, row)
	}
	plan := readAbsorbPlan(t, bench, claim.Intent.Ref, survivor, 0)
	if _, err := store.Absorb(t.Context(), g, claim, plan); err != nil {
		t.Fatal(err)
	}
}

func TestAbsorbSkipsReservedSpeakerNumber(t *testing.T) {
	t.Parallel()
	store, bench, g, claim := admitted(t)
	beginClaim(t, store, g, claim)
	pair := seedAbsorbPair(t, store, bench, claim)
	survivor := finalization.Ref{Owner: claim.Intent.Ref.Owner, ID: pair.SurvivorID}
	path := benchPath(survivor)
	target := read(t, bench, path)
	target["transcript_segments"] = []document{{"text": "first", "start": 1, "end": 2, "speaker_id": 98}}
	put(t, bench, path, target)
	donor := read(t, bench, conversationPath)
	donor["transcript_segments"] = []document{{"text": "second", "start": 1, "end": 2, "speaker_id": 0}}
	put(t, bench, conversationPath, donor)
	plan := readAbsorbPlan(t, bench, claim.Intent.Ref, survivor, 0)
	if _, err := store.Absorb(t.Context(), g, claim, plan); err != nil {
		t.Fatal(err)
	}
	speech := field[[]any](read(t, bench, path), "transcript_segments")
	if len(speech) != 2 {
		t.Fatalf("got %d segments", len(speech))
	}
	segment, ok := speech[1].(map[string]any)
	if !ok || segment["speaker_id"] != int64(100) {
		t.Fatalf("donor assigned speaker %v", segment["speaker_id"])
	}
}

func TestAbsorbKeepsProviderSpeakerBindings(t *testing.T) {
	t.Parallel()
	store, bench, g, claim := admitted(t)
	beginClaim(t, store, g, claim)
	pair := seedAbsorbPair(t, store, bench, claim)
	survivor := finalization.Ref{Owner: claim.Intent.Ref.Owner, ID: pair.SurvivorID}
	path := benchPath(survivor)
	target := read(t, bench, path)
	target["transcript_segments"] = []document{
		{"text": "first", "start": 1, "end": 2, "speaker_id": 4, "speaker_id_scope": "live:a", "speaker": "SPEAKER_02"},
	}
	put(t, bench, path, target)
	donor := read(t, bench, conversationPath)
	donor["transcript_segments"] = []document{
		{"text": "continued", "start": 1, "end": 2, "speaker_id": 0, "speaker_id_scope": "live:a", "speaker": "SPEAKER_2"},
		{"text": "new", "start": 3, "end": 4, "speaker_id": 1, "speaker_id_scope": "live:b", "speaker": "SPEAKER_02"},
		{"text": "again", "start": 5, "end": 6, "speaker_id_scope": "live:b", "speaker": "SPEAKER_2"},
	}
	put(t, bench, conversationPath, donor)
	plan := readAbsorbPlan(t, bench, claim.Intent.Ref, survivor, 0)
	if _, err := store.Absorb(t.Context(), g, claim, plan); err != nil {
		t.Fatal(err)
	}
	speech := field[[]any](read(t, bench, path), "transcript_segments")
	if len(speech) != 4 {
		t.Fatalf("got %d segments", len(speech))
	}
	for i, want := range []int64{4, 4, 5, 5} {
		segment, ok := speech[i].(map[string]any)
		if !ok || segment["speaker_id"] != want || segment["speaker_id_scope"] != []string{"live:a", "live:b"}[i/2] {
			t.Errorf("segment %d: got speaker %v scope %v", i, segment["speaker_id"], segment["speaker_id_scope"])
		}
	}
}
