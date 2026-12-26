package sessionstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestReleaseDoesNotHoldUnrelatedAudio(t *testing.T) {
	f := newCoverFixture(t)
	ctx := t.Context()
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expireThrough("owner", 3000)
	ref := f.docs.Raw.Doc("users/owner/deleted_conversations/recording")
	if _, err := ref.Set(ctx, map[string]any{"started_at": moment(1999), "created_at": moment(1998), "finished_at": moment(2041), "deleted_at": moment(4000)}); err != nil {
		t.Fatal(err)
	}
	claim := session.AllowanceClaim{Seconds: 100}
	if got := f.release("payment", claim, false); got.Chunks != 2 || got.OverLimit != 1 || !got.Retry || f.one(monthlyReserved) != 80 || f.one("SELECT capture_start_s FROM session_chunks WHERE metadata ? 'release_review'") != 2000 {
		t.Fatalf("release %+v", got)
	}
	if n := f.transcribe(5); n != 2 {
		t.Fatalf("transcribed %d", n)
	}
	if got := f.release("later", fullCover, false); got.Chunks != 0 || !got.Retry {
		t.Fatalf("retry %+v", got)
	}
}

func TestSealAfterPaymentStopsDispatchAndReturnsMinutes(t *testing.T) {
	f := newCoverFixture(t)
	ctx := t.Context()
	admitRecording(t, f.Store, "owner", 102000, 40)
	f.crowd(100000, recordedReads)
	if got := f.release("payment", session.AllowanceClaim{Seconds: 100}, false); got.Chunks != 1 || f.one(monthlyReserved) != 40 {
		t.Fatalf("payment %+v", got)
	}
	f.conversation("match", recording(101999, span{102000, 102040}))
	leases, err := f.Claim(ctx, session.GPU, 1, 120, time.Minute)
	if err != nil || len(leases) != 1 {
		t.Fatalf("claimed %d %v", len(leases), err)
	}
	if err = f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		ok, grantErr := f.Authorize(ctx, sc.Admitting(), leases[0].Chunk.Key, leases[0].Reservation())
		if ok {
			t.Error("granted after seal")
		}
		return grantErr
	}); err != nil || f.one(monthlyReserved) != 0 {
		t.Fatalf("reserved after seal %v", err)
	}
	if got := f.release("retry", fullCover, false); got.Recorded != 1 || got.Chunks != 0 {
		t.Fatalf("retry %+v", got)
	}
}
