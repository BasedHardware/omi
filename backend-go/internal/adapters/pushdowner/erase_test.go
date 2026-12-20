package pushdowner

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestEraseAuthoritySurvivesOnlyForItsExactJob(t *testing.T) {
	t.Parallel()
	b, s := bench(t)
	ctx := t.Context()
	target := pushd.CustodyErase{Bucket: "private", ConversationID: "a", MediaPath: "raw-live/u/a/m.bin", Path: "raw-live/u/a/m.bin", Generation: 31}
	tomb := "users/u/deleted_conversations/a"
	put(t, b, tomb, map[string]any{"conversation_id": "a", "deleted_at": testNow})
	digest := sha256.Sum256([]byte("erasure\x00u\x00a"))
	job := "conversation_erasure_jobs/" + hex.EncodeToString(digest[:20])
	put(t, b, job, map[string]any{"uid": "u", "conversation_id": "a", "accepted_at": testNow})
	if err := s.StageErase(ctx, "u", target, false); err != nil {
		t.Fatal(err)
	}
	gatePath := gateCollection + "/u"
	for _, kind := range []string{"audio_conversation_deletion", "explicit_memory_deletion"} {
		put(t, b, gatePath, gate("running", kind, testNow.Add(-24*time.Hour), nil))
		if err := s.BeginErase(ctx, "u", target); !errors.Is(err, ErrAuthority) {
			t.Fatal("borrowed a rival gate", err)
		}
	}
	put(t, b, gatePath, gate("completed", "audio_conversation_deletion", testNow, nil))
	put(t, b, tomb, map[string]any{"conversation_id": "a", "deleted_at": testNow, "legal_hold_deferred": true})
	if err := s.BeginErase(ctx, "u", target); !errors.Is(err, ErrAuthority) {
		t.Fatal("deferred hold", err)
	}
	put(t, b, tomb, map[string]any{"conversation_id": "a", "deleted_at": testNow})
	if err := s.BeginErase(ctx, "u", target); err != nil {
		t.Fatal(err)
	}
	if err := s.CheckWrite(ctx, "u", "a"); !errors.Is(err, ErrDestructiveOperation) {
		t.Fatal("inflight gate bypassed", err)
	}
	put(t, b, job, map[string]any{"uid": "u", "conversation_id": "a", "accepted_at": testNow.Add(time.Minute)})
	if err := s.BeginErase(ctx, "u", target); err != nil {
		t.Fatal(err)
	}
	if err := s.ResolveErase(ctx, "u", target); err != nil {
		t.Fatal(err)
	}
	if err := s.CheckWrite(ctx, "u", "sibling"); err != nil {
		t.Fatal(err)
	}
	latest, err := b.Raw.Doc(job).Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	accepted, ok := latest.Data()["accepted_at"].(time.Time)
	if !ok || !accepted.Equal(testNow.Add(time.Minute)) {
		t.Fatal("new obligation lost", err)
	}
	target.Generation++
	if err := s.StageErase(ctx, "u", target, false); err != nil {
		t.Fatal(err)
	}
	if err := s.BeginErase(ctx, "u", target); err != nil {
		t.Fatal(err)
	}
	if _, err := b.Raw.Doc(job).Delete(ctx); err != nil {
		t.Fatal(err)
	}
	put(t, b, job, latest.Data())
	if err := s.ResolveErase(ctx, "u", target); !errors.Is(err, ErrAuthority) {
		t.Fatal("settled a replacement job", err)
	}
}

func TestUnrelatedGateCannotStageErase(t *testing.T) {
	t.Parallel()
	b, s := bench(t)
	ctx := t.Context()
	path := gateCollection + "/u"
	put(t, b, path, gate("running", "explicit_memory_deletion", testNow, nil))
	for _, prefix := range []string{pushd.CustodyMediaPrefix, pushd.CustodyManifestPrefix} {
		target := pushd.CustodyErase{Bucket: "private", ConversationID: "a", MediaPath: "raw-live/u/a/m.bin", Path: prefix + "/u/a/m.bin", Generation: 31}
		if err := s.StageErase(ctx, "u", target, false); !errors.Is(err, ErrAuthority) {
			t.Fatal("unrelated gate staged erase", err)
		}
		if err := s.CheckReusable(ctx, "u", target); err != nil {
			t.Fatal("stranded object", err)
		}
	}
	put(t, b, path, gate("completed", "explicit_memory_deletion", testNow, nil))
	if err := s.CheckWrite(ctx, "u", "sibling"); err != nil {
		t.Fatal(err)
	}
}
