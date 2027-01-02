package playbackworker

import (
	"context"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

func TestLockOwnership(t *testing.T) {
	s := store{Config{Redis: redistest.Open(t, os.Getenv), Stage: "dev"}}
	var j job
	j.Conversation, j.FileID = redistest.Unique(t, "conv"), "conversation"
	ctx := t.Context()
	token, err := s.acquire(ctx, j)
	if err != nil {
		t.Fatal(err)
	}
	if err = s.release(ctx, j, "wrong"); err != nil {
		t.Fatal(err)
	}
	if _, err = s.acquire(ctx, j); !errors.Is(err, errLocked) {
		t.Fatal(err)
	}
	if err = s.release(ctx, j, token); err != nil {
		t.Fatal(err)
	}
	if _, exists, e := s.Redis.Get(ctx, s.key(j)); e != nil || exists {
		t.Fatal(exists, e)
	}
}

func TestVersionFence(t *testing.T) {
	bench := docstoretest.Open(t)
	s := store{Config{Docs: bench.Store, Redis: redistest.Open(t, os.Getenv), Stage: redistest.Unique(t, "dev"),
		CheckWrite: func(context.Context, string, string) error { return nil }, Cutover: func(*docstore.Tx, string) (bool, error) { return false, nil }}}
	data, _ := fixture(t)
	ctx := t.Context()
	for id, d := range map[string]doc{"c": data.owner, "r": data.recordings["r"]} {
		if _, e := bench.Raw.Doc("users/u/conversations/"+id).Set(ctx, d); e != nil {
			t.Fatal(e)
		}
	}
	j, err := parse(task(t, v2, 0))
	if err != nil {
		t.Fatal(err)
	}
	token, err := s.acquire(ctx, j)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if e := s.release(ctx, j, token); e != nil {
			t.Error(e)
		}
	}()
	call := apitest.CallForTest(t, "")
	snap, err := s.load(ctx, call, j)
	if err != nil {
		t.Fatal(err)
	}
	b := &build{job: j, snapshot: snap, token: token}
	if err = s.check(ctx, call, b, doc{"playback_eager_epoch": "test"}); err != nil {
		t.Fatal(err)
	}
	b.snapshot, err = s.load(ctx, call, j)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = bench.Raw.Doc("users/u/conversations/r").Set(ctx, doc{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	if err = s.check(ctx, call, b, doc{"conversation_audio": "stale"}); !errors.Is(err, errRetry) {
		t.Fatal(err)
	}
	bench.Mark(t, "u", doc{"wipe_status": "pending"})
	if _, err = s.load(ctx, call, j); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatal(err)
	}
}

func TestQuarantineAuthority(t *testing.T) {
	bench := docstoretest.Open(t)
	s := store{Config{Docs: bench.Store, Cutover: func(*docstore.Tx, string) (bool, error) { return false, nil }}}
	j, err := parse(task(t, v2, 0))
	if err != nil {
		t.Fatal(err)
	}
	for _, id := range []string{"c", "r"} {
		for key, value := range map[string]any{"pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"} {
			data, _ := fixture(t)
			for name, d := range map[string]doc{"c": data.owner, "r": data.recordings["r"]} {
				if name == id {
					d[key] = value
				}
				if _, err := bench.Raw.Doc("users/u/conversations/"+name).Set(t.Context(), d); err != nil {
					t.Fatal(err)
				}
			}
			if _, err := s.load(t.Context(), apitest.CallForTest(t, ""), j); !errors.Is(err, pb.ErrDeleted) {
				t.Errorf("%s %s: %v", id, key, err)
			}
		}
	}
}

func TestALockWhoseReplyWasLostIsHeldByItsWorker(t *testing.T) {
	var j job
	j.Conversation, j.FileID = redistest.Unique(t, "conv"), "audio"
	client, lost := redistest.Lossy(t, os.Getenv, j.Conversation)
	s := store{Config{Redis: client, Stage: "dev"}}
	token, err := s.acquire(t.Context(), j)
	if err != nil || lost() != 1 {
		t.Fatalf("acquire: %v after %d lost replies", err, lost())
	}
	if _, err = s.acquire(t.Context(), j); !errors.Is(err, errLocked) {
		t.Fatal(err)
	}
	if err = s.release(t.Context(), j, token); err != nil {
		t.Fatal(err)
	}
	if _, err = s.acquire(t.Context(), j); err != nil {
		t.Fatal(err)
	}
}

func TestPackedSourceFingerprintAndDeletion(t *testing.T) {
	bench := docstoretest.Open(t)
	s := store{Config{Docs: bench.Store, Cutover: func(*docstore.Tx, string) (bool, error) { return false, nil }}}
	data, _ := fixture(t)
	r := data.recordings["r"]
	files, err := pb.Rows(r["audio_files"])
	if err != nil {
		t.Fatal(err)
	}
	f := files[0]
	f["chunk_timestamps"] = []any{10.1249, 12.5}
	f["chunk_spans"] = []any{doc{"start": 10.125, "end": 11.875}, doc{"start": 12.5, "end": 13.75}}
	plain, err := pb.Snapshot("c", data.owner, data.recordings, data.ordinary)
	if err != nil {
		t.Fatal(err)
	}
	want, err := digest(plain.Material)
	if err != nil {
		t.Fatal(err)
	}
	f["chunk_spans"] = "z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA=="
	for id, d := range map[string]doc{"c": data.owner, "r": r} {
		if _, e := bench.Raw.Doc("users/u/conversations/"+id).Set(t.Context(), d); e != nil {
			t.Fatal(e)
		}
	}
	j, err := parse(task(t, v2, 0))
	if err != nil {
		t.Fatal(err)
	}
	snap, err := s.load(t.Context(), apitest.CallForTest(t, ""), j)
	if err != nil {
		t.Fatal(err)
	}
	plan, err := pb.Snapshot("c", snap.owner, snap.recordings, snap.ordinary)
	if err != nil {
		t.Fatal(err)
	}
	got, err := digest(plan.Material)
	if err != nil || got != want || len(plan.Parts) != 1 || len(plan.Parts[0].Windows) != 2 {
		t.Fatalf("packed source changed the clipped plan: %v", err)
	}
}

func TestDamagedSiblingDoesNotBlockClaimedAudio(t *testing.T) {
	bench := docstoretest.Open(t)
	s := store{Config{Docs: bench.Store, Cutover: func(*docstore.Tx, string) (bool, error) { return false, nil }}}
	j, err := parse(task(t, v2, 0))
	if err != nil {
		t.Fatal(err)
	}
	data, _ := fixture(t)
	recording := data.recordings["r"]
	files, err := pb.Rows(recording["audio_files"])
	if err != nil {
		t.Fatal(err)
	}
	recording["audio_files"] = append(files, doc{"id": "bad", "chunk_spans": "z1:bad", "chunk_timestamps": []any{1.0}})
	aliases, err := pb.Rows(data.owner["audio_files"])
	if err != nil {
		t.Fatal(err)
	}
	pieces, err := pb.Rows(data.owner["recording_pieces"])
	if err != nil {
		t.Fatal(err)
	}
	data.owner["audio_files"] = append(aliases, doc{"id": "other", "recording_id": "r", "recording_file_id": "bad"})
	data.owner["recording_pieces"] = append(pieces, doc{"recording_id": "r", "audio_file_id": "bad", "start": 0.0, "end": 1.0})
	for id, d := range map[string]doc{"c": data.owner, "r": recording} {
		if _, e := bench.Raw.Doc("users/u/conversations/"+id).Set(t.Context(), d); e != nil {
			t.Fatal(e)
		}
	}
	snap, err := s.load(t.Context(), apitest.CallForTest(t, ""), j)
	if err != nil {
		t.Fatal(err)
	}
	plan, err := pb.Snapshot("c", snap.owner, snap.recordings, snap.ordinary)
	if err != nil || len(plan.Parts) != 1 || plan.Parts[0].File["id"] != "f" || len(plan.Parts[0].Windows) != 2 {
		t.Fatal("healthy trimmed window lost", err)
	}
}

// A withdrawn conversation is refused, and a withdrawn recording adds nothing to one that stays.
func TestWithdrawnAuthority(t *testing.T) {
	bench := docstoretest.Open(t)
	s := store{Config{Docs: bench.Store, Cutover: func(*docstore.Tx, string) (bool, error) { return false, nil }}}
	j, err := parse(task(t, v2, 0))
	if err != nil {
		t.Fatal(err)
	}
	for _, value := range []any{true, time.Unix(1, 0)} {
		for _, id := range []string{"c", "r"} {
			data, _ := fixture(t)
			for name, d := range map[string]doc{"c": data.owner, "r": data.recordings["r"]} {
				if name == id {
					d["v3_owner_deleted"] = value
				}
				if _, err := bench.Raw.Doc("users/u/conversations/"+name).Set(t.Context(), d); err != nil {
					t.Fatal(err)
				}
			}
			out, err := s.load(t.Context(), apitest.CallForTest(t, ""), j)
			if id == "c" {
				if !errors.Is(err, pb.ErrDeleted) {
					t.Errorf("%v: %v", value, err)
				}
				continue
			}
			if err != nil {
				t.Fatal(err)
			}
			plan, err := pb.Snapshot("c", out.owner, out.recordings, out.ordinary)
			if err != nil || len(plan.Parts) != 0 {
				t.Errorf("%v: %d parts, %v", value, len(plan.Parts), err)
			}
		}
	}
}
