package batchledger

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestBindSerializesWithPinFlip(t *testing.T) {
	t.Parallel()
	f := setup(t)
	a := queue.AdmittingForTest(t, ownerID)
	start := make(chan struct{})
	bind := make(chan error, 1)
	go func() {
		<-start
		_, err := f.ledger.BindAdmission(t.Context(), a, f.receipt())
		bind <- err
	}()
	close(start)
	flipErr := f.ledger.HandBack(t.Context(), a, f.owner, rules.Head{})
	bindErr := <-bind
	if flipErr != nil {
		t.Fatal(flipErr)
	}
	if errors.Is(bindErr, ErrPin) {
		if f.bench.Exists(t, contentPath) {
			t.Fatal("bind after pin flip created a content row")
		}
		return
	}
	if bindErr != nil {
		t.Fatal(bindErr)
	}
	pinVersion, _ := f.row(t, f.pin)
	ledgerVersion, _ := f.row(t, contentPath)
	if !ledgerVersion.Before(pinVersion) {
		t.Fatal("stale binding committed after the pin flip")
	}
}

// A revocable docstore capability lets the test expire the claim after the
// callback has staged the write but before Fenced's final capability check.
type revocableLive struct{ revoked atomic.Bool }

func (*revocableLive) Tenant() string { return ownerID }

func (l *revocableLive) Err() error {
	if l.revoked.Load() {
		return queue.ErrLease
	}
	return nil
}

func TestFencedWriteLosesLeaseBeforeCommit(t *testing.T) {
	t.Parallel()
	f := setup(t)
	r := f.receipt()
	ref, err := f.ledger.contentRef(ownerID, r.Authority.ContentID)
	if err != nil {
		t.Fatal(err)
	}
	live := &revocableLive{}
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	staged := make(chan struct{})
	release := make(chan struct{})
	finished := make(chan error, 1)
	go func() {
		_, err := f.ledger.fenced(ctx, live, ownerID, func(tx transaction) error {
			if err := f.ledger.check(tx, r.Authority); err != nil {
				return err
			}
			if err := tx.tx.Create(ref, newContent(r)); err != nil {
				return err
			}
			close(staged)
			<-release
			return nil
		})
		finished <- err
	}()
	select {
	case <-staged:
		live.revoked.Store(true)
		close(release)
	case err := <-finished:
		t.Fatalf("failed before staging: %v", err)
	case <-ctx.Done():
		close(release)
		t.Fatal(ctx.Err())
	}
	if err := <-finished; !errors.Is(err, queue.ErrLease) {
		t.Fatalf("late write = %v", err)
	}
	if f.bench.Exists(t, contentPath) {
		t.Fatal("late write became visible")
	}
	f.bind(t)
}

func TestGlobalFreezeSerializesWithVisibleWrite(t *testing.T) {
	t.Parallel()
	f := setup(t)
	r := f.receipt()
	ref, err := f.ledger.contentRef(ownerID, r.Authority.ContentID)
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	a := queue.AdmittingForTest(t, ownerID)
	freezing := make(chan error, 1)
	started := false
	writeErr := f.ledger.admissionTxn(ctx, a, ownerID, func(tx transaction) error {
		if err := f.ledger.check(tx, r.Authority); err != nil {
			return err
		}
		if !started {
			started = true
			go func() {
				_, err := f.bench.Raw.Doc(globalEpochPath).Set(ctx, epochFields(true))
				freezing <- err
			}()
		}
		return tx.tx.Create(ref, newContent(r))
	})
	if !started {
		t.Fatalf("fence failed before the epoch race: %v", writeErr)
	}
	if err := <-freezing; err != nil {
		t.Fatal(err)
	}
	switch {
	case errors.Is(writeErr, ErrPrivacy):
		if f.bench.Exists(t, contentPath) {
			t.Fatal("write became visible under a frozen epoch")
		}
	case writeErr == nil:
		writeVersion, _ := f.row(t, contentPath)
		freezeVersion, _ := f.row(t, globalEpochPath)
		if !writeVersion.Before(freezeVersion) {
			t.Fatal("write committed after the epoch freeze")
		}
	default:
		t.Fatal(writeErr)
	}
}

func TestPartReplayWritesNothingAndHonorsTargetTombstone(t *testing.T) {
	t.Parallel()
	f := setup(t)
	r := f.receipt()
	r.Authority.ConversationIDs = []string{"source"}
	id := batch.EffectID{Authority: r.Authority, SegmentID: "unit.with.dot", PartID: "part:1"}
	edit := batch.ConversationEdit{ID: id, ConversationID: "target", Digest: "plan", SpeechSeconds: 1.25}
	row := newContent(r)
	row["batch_go"] = goContent{
		Digest: r.Digest, Accepted: r.Accepted,
		Parts: map[string]partReceipt{
			"unit.with.dot:part:1": {Digest: "plan", ConversationID: "target", SpeechSeconds: 1.25},
		},
	}
	f.put(t, contentPath, row)
	f.put(t, conversationPath, map[string]any{"revision": 1})
	beforeLedger, _ := f.row(t, contentPath)
	beforeConversation, _ := f.row(t, conversationPath)
	g := queue.GuardedForTest(t, ownerID, "project")
	receipt, err := f.ledger.ApplyPart(t.Context(), g, edit)
	if err != nil || receipt.Changed || receipt.Digest != "plan" || receipt.SpeechSeconds != 1.25 ||
		receipt.ConversationID != "target" {
		t.Fatalf("part replay = %v, %v", receipt, err)
	}
	if got := f.meter.counts["privacy_read"]; got != 5 {
		t.Fatalf("part replay = %d privacy reads, want 5", got)
	}
	edit.Digest = "changed-plan"
	if _, err := f.ledger.ApplyPart(t.Context(), g, edit); !errors.Is(err, ErrConflict) {
		t.Fatalf("changed part = %v", err)
	}
	edit.ID.PartID = "new"
	if _, err := f.ledger.ApplyPart(t.Context(), g, edit); !errors.Is(err, ErrProjectionDeferred) {
		t.Fatalf("new effect = %v", err)
	}
	f.put(t, deletedPath, map[string]any{})
	edit.Digest, edit.ID.PartID = "plan", "part:1"
	if _, err := f.ledger.ApplyPart(t.Context(), g, edit); !errors.Is(err, ErrPrivacy) {
		t.Fatalf("tombstoned target replay = %v", err)
	}
	if _, err := f.ledger.ApplyPart(t.Context(), queue.Guarded{}, edit); !errors.Is(err, queue.ErrLease) {
		t.Fatalf("expired guard replay = %v", err)
	}
	afterLedger, _ := f.row(t, contentPath)
	afterConversation, _ := f.row(t, conversationPath)
	if !beforeLedger.Equal(afterLedger) || !beforeConversation.Equal(afterConversation) || f.meter.counts["write"] != 0 {
		t.Fatal("part replay rewrote a document")
	}
}

type fixedContentID string

func (id fixedContentID) ContentForUpload(context.Context, queue.Admitting, batch.EraseScope) (string, error) {
	return string(id), nil
}

func TestEraseChecksExactFence(t *testing.T) {
	t.Parallel()
	f := setup(t)
	a := queue.AdmittingForTest(t, ownerID)

	scope := batch.EraseScope{Owner: f.owner, Kind: "conversation", ConversationID: "target"}
	if err := f.ledger.CheckErase(t.Context(), a, scope); !errors.Is(err, ErrEraseUnverified) {
		t.Fatalf("missing tombstone = %v", err)
	}
	f.put(t, deletedPath, map[string]any{})
	if err := f.ledger.CheckErase(t.Context(), a, scope); err != nil {
		t.Fatal(err)
	}

	scope.Kind = "protection"
	scope.PrivacyGeneration = 8
	if err := f.ledger.CheckErase(t.Context(), a, scope); !errors.Is(err, ErrEraseUnverified) {
		t.Fatalf("missing generation fence = %v", err)
	}
	f.put(t, privacyPath, privacyFields(8, "purging", "11111111111111111111111111111111"))
	if err := f.ledger.CheckErase(t.Context(), a, scope); err != nil {
		t.Fatal(err)
	}

	scope.Kind = "owner_cancel"
	scope.UploadID = "upload"
	scope.PrivacyGeneration = 7
	row := newContent(f.receipt())
	row["status"] = "owner_cancelled"
	f.put(t, contentPath, row)
	if err := f.ledger.CheckErase(t.Context(), a, scope); !errors.Is(err, ErrEraseUnverified) {
		t.Fatalf("cancel without content identity = %v", err)
	}
	f.ledger.config.CancelContent = fixedContentID("content")
	if err := f.ledger.CheckErase(t.Context(), a, scope); err != nil {
		t.Fatal(err)
	}
	scope.UploadID = "other"
	if err := f.ledger.CheckErase(t.Context(), a, scope); !errors.Is(err, ErrEraseUnverified) {
		t.Fatalf("wrong cancellation = %v", err)
	}

	scope.Kind = "account"
	f.bench.Mark(t, ownerID, map[string]any{"wipe_status": "cancelled"})
	if err := f.ledger.CheckErase(t.Context(), a, scope); !errors.Is(err, ErrEraseUnverified) {
		t.Fatalf("cancelled deletion = %v", err)
	}
	f.bench.Mark(t, ownerID, map[string]any{})
	if err := f.ledger.CheckErase(t.Context(), a, scope); !errors.Is(err, ErrEraseUnverified) {
		t.Fatalf("malformed deletion intent = %v", err)
	}
	f.bench.Mark(t, ownerID, map[string]any{"wipe_status": "running"})
	if err := f.ledger.CheckErase(t.Context(), a, scope); err != nil {
		t.Fatal(err)
	}
}

var _ docstore.Live = (*revocableLive)(nil)
