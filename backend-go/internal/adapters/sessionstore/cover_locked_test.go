package sessionstore

import (
	"cmp"
	"context"
	"fmt"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const day = 24 * time.Hour

// lockCopy ages the stored copy of the owner's clip, puts it under a hold and opens the locked hours around it.
func (f coverFixture) lockCopy(age time.Duration) {
	f.t.Helper()
	written := time.Now().Add(-age)
	f.exec(`UPDATE session_chunks SET object_generation=$1 WHERE uid='owner' AND capture_start_s=1000`, written.UnixMicro())
	f.bucket.held[clipKey(1000)] = true
	f.locked = session.LockedUploads{From: written.Add(-time.Hour), Until: written.Add(time.Hour)}
}

// The bucket's age rule leaves a copy alone while it is under a hold, so the audio is still there to pay for.
func TestALockedCopyOutlivesTheAgeRule(t *testing.T) {
	t.Parallel()
	none := PaidRelease{State: "none"}
	for name, c := range map[string]struct {
		age     time.Duration
		change  func(coverFixture)
		want    PaidRelease
		lookups int // for each of the two releases, and none means the owner is not listed
	}{
		"locked":               {age: 20 * day, want: PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}, lookups: 1},
		"the lock is off":      {age: 20 * day, change: func(f coverFixture) { delete(f.bucket.held, clipKey(1000)) }, want: PaidRelease{State: "none", Gone: 1}, lookups: 1},
		"deleted":              {age: 20 * day, change: func(f coverFixture) { f.bucket.changed[clipKey(1000)] = 0 }, want: PaidRelease{State: "none", Gone: 1}, lookups: 1},
		"written before":       {age: 20 * day, change: func(f coverFixture) { f.locked.From = f.locked.Until }, want: none},
		"written after":        {age: 20 * day, change: func(f coverFixture) { f.locked.Until = f.locked.From }, want: none},
		"a day before its end": {age: 59*day - time.Hour, want: PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}, lookups: 1},
		"on the last day":      {age: 59*day + time.Hour, want: none},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			f.lockCopy(c.age)
			if c.change != nil {
				c.change(f)
			}
			if listed := slices.Equal(f.due(), []string{"owner"}); listed != (c.lookups > 0) {
				t.Fatalf("listed = %t", listed)
			}
			if got := f.release("payment", fullCover, true); got != c.want {
				t.Fatalf("dry run = %+v", got)
			}
			if got := f.release("payment", fullCover, false); got != c.want || f.bucket.lookups != 2*c.lookups {
				t.Fatalf("release = %+v after %d lookups", got, f.bucket.lookups)
			}
			if n := f.transcribe(4); n != int(c.want.Chunks) {
				t.Fatalf("transcribed %d", n)
			}
			// sessionprivacy's Refresh finds the copy by its own time once it is transcribed, too.
			if n := f.one(`SELECT count(*) FROM session_chunks WHERE state='complete' AND object_uri IS NOT NULL
				AND object_generation>1000000000000000 AND received_at>now()-interval '1 day'`); n != float64(c.want.Chunks) {
				t.Fatalf("transcribed with their copy still named = %v", n)
			}
		})
	}
}

func TestPaymentSpendsLimitedAllowanceOnFirstNamedFile(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 6)
	admitRecording(t, f.Store, "owner", 2000, 6)
	f.expireThrough("owner", 2000)
	f.exec(`UPDATE sessions SET target_conversation_id='recording' WHERE session_id IN (SELECT session_id FROM session_chunks WHERE capture_start_s=1000);
 INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at,capture_start_s,capture_end_s)
 VALUES ('owner','bss_distinct',now(),now(),1071,1077)`)
	got := f.release("limited", session.AllowanceClaim{Seconds: 6}, false)
	if got.Chunks != 1 || got.OverLimit != 1 || f.one("SELECT capture_start_s FROM session_chunks WHERE state='pending'") != 1000 {
		t.Fatalf("limited payment = %+v", got)
	}
}

func TestAnotherHoldCannotReleaseACopyOrConsumeTheAllowance(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	admitRecording(t, f.Store, "owner", 2000, 40)
	f.expireThrough("owner", 2000)
	f.bucket.barred = clipKey(1000)
	got := f.release("paid", session.AllowanceClaim{Seconds: 40}, false)
	if got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1, Barred: 1}) || f.one(monthlyReserved) != 40 || f.one(`SELECT capture_start_s FROM session_chunks WHERE state='failed'`) != 1000 {
		t.Fatalf("release = %+v", got)
	}
}

// Other audio goes sooner, so it takes the owner's allowance first, however old the locked audio is.
func TestLockedAudioWaitsForTheRest(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expireThrough("owner", 2000)
	f.lockCopy(20 * day)
	if got := f.release("one", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 2, Seconds: 80, Reopened: 1, OverLimit: 1}) {
		t.Fatalf("first = %+v", got)
	}
	if waits := f.one(`SELECT capture_start_s FROM session_chunks WHERE state='failed'`); waits != 1000 {
		t.Fatalf("still closed = %v", waits)
	}
	if got := f.release("two", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}) {
		t.Fatalf("second = %+v", got)
	}
}

// In the last week of its lock the audio waits no longer: it is the oldest that the owner has.
func TestLockedAudioComesFirstWhenItsLockEnds(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		age   time.Duration
		waits float64
	}{"before the last week": {52*day - time.Hour, 1000}, "in the last week": {52*day + time.Hour, 2000}} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			admitRecording(t, f.Store, "owner", 2000, 40)
			f.expire("owner")
			f.lockCopy(c.age)
			if got := f.release("one", session.AllowanceClaim{Seconds: 40}, false); got.Reopened+got.Chunks < 1 || got.Seconds != 40 {
				t.Fatalf("release = %+v", got)
			}
			if waits := f.one(`SELECT capture_start_s FROM session_chunks WHERE allowance_deadline IS NOT NULL`); waits != c.waits {
				t.Fatalf("still waits = %v", waits)
			}
		})
	}
}

// A review has only so many hours a day, so the owner whose audio goes first is answered first.
func TestTheReviewListsLockedAudioByWhenItsLockEnds(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		age  time.Duration
		want []string
	}{"weeks to go": {20 * day, []string{"neighbour", "owner"}}, "the last days": {58 * day, []string{"owner", "neighbour"}}} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newCoverFixture(t)
			for _, uid := range []string{"owner", "neighbour"} {
				admitRecording(t, f.Store, uid, 1000, 40)
				f.expire(uid)
			}
			f.lockCopy(c.age)
			f.exec(`UPDATE session_chunks SET received_at=now()-CASE uid WHEN 'owner' THEN $1::interval ELSE interval '5 days' END`, c.age)
			due, _, err := f.CoverDue(t.Context(), "", 10)
			if err != nil {
				t.Fatal(err)
			}
			slices.SortFunc(due, func(a, b CoverDueOwner) int { return cmp.Compare(a.Oldest, b.Oldest) })
			var got []string
			for _, owner := range due {
				got = append(got, owner.UID)
			}
			if !slices.Equal(got, c.want) {
				t.Fatalf("answered in the order %v", got)
			}
		})
	}
}

// batch gives the owner n more expired clips of a second, right after the one at 1000, with copies as old as that one.
func (f coverFixture) batch(n int) {
	f.t.Helper()
	f.exec(`INSERT INTO session_chunks SELECT (jsonb_populate_record(c,jsonb_build_object('chunk_key',lpad(n::text,64,'0'),
 'capture_start_s',1000+n,'capture_end_s',1001+n))).* FROM session_chunks c,generate_series(1,$1::int) n WHERE c.capture_start_s=1000`, n)
}

// One storage call asks about copyChecks copies. What it cannot reopen hides nothing behind it.
func TestLockedAudioBehindManyCopies(t *testing.T) {
	t.Parallel()
	t.Run("many without a lock", func(t *testing.T) {
		t.Parallel()
		f := newCoverFixture(t)
		admitRecording(t, f.Store, "owner", 1000, 1)
		f.expire("owner")
		f.lockCopy(20 * day)
		f.batch(2 * copyChecks)
		delete(f.bucket.held, clipKey(1000))
		f.bucket.held[session.IdempotencyKey(fmt.Sprintf("%064d", 2*copyChecks))] = true
		if got := f.release("one", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 1, Reopened: 1, Gone: 2 * copyChecks}) {
			t.Fatalf("release = %+v", got)
		}
	})
	t.Run("many locked before one that goes by its age", func(t *testing.T) {
		t.Parallel()
		f := newCoverFixture(t)
		admitRecording(t, f.Store, "owner", 1000, 1)
		admitRecording(t, f.Store, "owner", 9000, 1)
		f.expireThrough("owner", 9000)
		f.lockCopy(20 * day)
		f.batch(copyChecks + 10)
		for n := range copyChecks + 10 {
			f.bucket.held[session.IdempotencyKey(fmt.Sprintf("%064d", n+1))] = true
		}
		if got := f.release("one", fullCover, false); got.Chunks != 1 || got.Reopened != 1 {
			t.Fatalf("release = %+v", got)
		}
		if left := f.one(`SELECT count(*) FROM session_chunks WHERE state='failed' AND capture_start_s=9000`); left != 0 {
			t.Fatal("the clip that goes sooner still waits")
		}
	})
}

// Held audio is paid for by its age, also when its copy is an old one that was used again.
func TestHeldAudioWithAnOldCopyDoesNotWait(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	admitRecording(t, f.Store, "owner", 2000, 40)
	f.lockCopy(20 * day)
	if got := f.release("one", session.AllowanceClaim{Seconds: 40}, false); got.Chunks != 1 {
		t.Fatalf("release = %+v", got)
	}
	if waits := f.one(`SELECT capture_start_s FROM session_chunks WHERE allowance_deadline IS NOT NULL`); waits != 2000 {
		t.Fatalf("still waits = %v", waits)
	}
}

// The uploads that got a lock are those from December 23, 20:45 UTC to the end of December 25.
func TestTheHoursOfTheLocks(t *testing.T) {
	t.Parallel()
	want := session.LockedUploads{
		From:  time.Date(2026, time.December, 23, 20, 45, 0, 0, time.UTC),
		Until: time.Date(2026, time.December, 26, 0, 0, 0, 0, time.UTC),
	}
	if got := New(nil, nil).locked; got != want {
		t.Fatalf("locked = %v", got)
	}
}

// Audio that is gone is nothing to wait for.
func TestLockedAudioDoesNotWaitForAudioThatIsGone(t *testing.T) {
	t.Parallel()
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expireThrough("owner", 2000)
	f.lockCopy(20 * day)
	f.bucket.changed[clipKey(2000)] = 0
	if got := f.release("one", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1, Gone: 1}) {
		t.Fatalf("release = %+v", got)
	}
}

// stagingBucket has every copy at the generation its row names, unless a test
// deletes it (zero) or replaces it (another generation). A copy goes by its age unless
// a test puts it under a hold.
type stagingBucket struct {
	mu      sync.Mutex
	changed map[session.IdempotencyKey]int64
	held    map[session.IdempotencyKey]bool
	barred  session.IdempotencyKey
	fail    error
	during  func()
	lookups int
}

func (b *stagingBucket) Stored(_ context.Context, _ queue.Admitting, chunks []session.Chunk) ([]session.StagedCopy, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.lookups += len(chunks)
	if b.during != nil {
		b.during()
	}
	stored := make([]session.StagedCopy, len(chunks))
	for i, c := range chunks {
		generation, changed := b.changed[c.Key]
		switch {
		case changed && generation != c.Object.Generation:
		case b.barred == c.Key:
			stored[i] = session.CopyBarred
		case b.held[c.Key]:
			stored[i] = session.CopyHeld
		default:
			stored[i] = session.CopyStored
		}
	}
	return stored, b.fail
}
