package sessionstore

import (
	"context"
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestPaymentRespectsDistinctTarget(t *testing.T) {
	for _, gap := range []int{65, 120, 121} {
		for _, named := range []bool{true, false} {
			t.Run(fmt.Sprintf("gap%d/named%t", gap, named), func(t *testing.T) {
				f := newCoverFixture(t)
				f.automatic = true
				admitRecording(t, f.Store, "owner", 1000, 6)
				f.expire("owner")
				if named {
					f.exec("UPDATE sessions SET target_conversation_id='recording'")
				}
				f.exec(`INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at,capture_start_s,capture_end_s)
 VALUES ('owner','bss_distinct',now(),now(),1006+$1::int,1012+$1::int)`, gap)
				if len(f.due()) != 1 {
					t.Error("missing from scheduled review")
				}
				if !named && gap <= 120 {
					for _, key := range []string{"payment", "again"} {
						if got := f.release(key, fullCover, false); got.Chunks != 0 || got.State != "capped" || got.Deferred != 1 || f.heldSeconds() != 6 {
							t.Fatalf("waiting for review = %+v", got)
						}
					}
					f.exec("UPDATE session_privacy_purges SET capture_start_s=2000,capture_end_s=2006")
				}
				if got := f.release("next", fullCover, false); got.Reopened != 1 {
					t.Fatalf("release = %+v", got)
				}
			})
		}
	}
}

func TestPaymentSpendsLimitedAllowanceOnFirstNamedFile(t *testing.T) {
	f := newCoverFixture(t)
	f.automatic = true
	admitRecording(t, f.Store, "owner", 1000, 6)
	admitRecording(t, f.Store, "owner", 2000, 6)
	f.expireThrough("owner", 3000)
	f.exec(`UPDATE sessions SET target_conversation_id='recording' WHERE session_id IN (SELECT session_id FROM session_chunks WHERE capture_start_s=1000);
 INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at,capture_start_s,capture_end_s)
 VALUES ('owner','bss_distinct',now(),now(),1071,1077)`)
	got := f.release("limited", session.AllowanceClaim{Seconds: 6}, false)
	if got.Chunks != 1 || got.OverLimit != 1 || f.one("SELECT capture_start_s FROM session_chunks WHERE state='pending'") != 1000 {
		t.Fatalf("limited payment = %+v", got)
	}
}

type barredPrefix struct{ reads int }

func (b *barredPrefix) Stored(_ context.Context, _ queue.Admitting, chunks []session.Chunk) ([]session.StoredCopy, error) {
	b.reads += len(chunks)
	results := make([]session.StoredCopy, len(chunks))
	for i, c := range chunks {
		results[i] = session.StoredCopy{Found: true, Barred: string(c.Key) != fmt.Sprintf("a%063d", 2049)}
	}
	return results, nil
}

func TestPaymentContinuesPastBarredCopies(t *testing.T) {
	f := newCoverFixture(t)
	f.automatic = true
	admitRecording(t, f.Store, "owner", 1000, 1)
	f.copies("a", 2049, "1 day")
	f.expireThrough("owner", 1e12)
	f.exec("DELETE FROM session_chunks WHERE capture_start_s=1000")
	b := &barredPrefix{}
	f.Copies = b
	if got := f.release("first", fullCover, false); !got.Retry || got.Barred != 2048 || got.Gone != 0 || b.reads != 2048 || got.OverLimit != 1 || got.Chunks != 0 {
		t.Fatalf("first = %+v reads=%d", got, b.reads)
	}
	if got := f.release("next", fullCover, false); got.Retry || got.Reopened != 1 || f.heldSeconds() != 2048 || f.one("SELECT count(*) FROM session_chunks WHERE metadata ? 'copy_gone'") != 0 {
		t.Fatalf("next = %+v", got)
	}
}

func (f coverFixture) heldSeconds() int64 {
	f.t.Helper()
	var seconds int64
	if err := f.queue.Tenant(f.t.Context(), "owner", func(sc *queue.Scope) error {
		held, err := f.HeldAudio(f.t.Context(), sc.Admitting())
		seconds = held.Seconds
		return err
	}); err != nil {
		f.t.Fatal(err)
	}
	return seconds
}

func TestPaymentStopsReviewAtCopyAgeLimit(t *testing.T) {
	f := newCoverFixture(t)
	f.automatic = true
	admitRecording(t, f.Store, "owner", 1000, 6)
	f.expire("owner")
	f.bucket.barred = true
	if got := f.release("barred", fullCover, false); got.Barred != 1 || f.heldSeconds() != 6 {
		t.Fatalf("barred = %+v", got)
	}
	f.exec("UPDATE session_chunks SET received_at=now()-interval '15 days'")
	if got := f.release("aged", fullCover, false); got.Closed != 1 || got.Barred != 0 || f.heldSeconds() != 0 || len(f.due()) != 0 {
		t.Fatalf("aged = %+v", got)
	}
}

func TestPaymentDoesNotSkipAnEarlierFileThatExceedsAllowance(t *testing.T) {
	f := newCoverFixture(t)
	f.automatic = true
	admitRecording(t, f.Store, "owner", 1000, 30)
	admitRecording(t, f.Store, "owner", 2000, 5)
	f.expireThrough("owner", 3000)
	if got := f.release("limited", session.AllowanceClaim{Seconds: 6}, false); got.Chunks != 0 || got.OverLimit != 2 {
		t.Fatalf("limited payment = %+v", got)
	}
}
