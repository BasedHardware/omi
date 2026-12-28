package sessionstore

import (
	"slices"
	"testing"
	"time"
)

const day = 24 * time.Hour

// lockCopy ages the stored copy of the owner's clip, puts it under a hold and opens the locked hours around it.
func (f coverFixture) lockCopy(start float64, age time.Duration) {
	f.t.Helper()
	written := time.Now().Add(-age)
	f.exec(`UPDATE session_chunks SET object_generation=$2 WHERE uid='owner' AND capture_start_s=$1`, start, written.UnixMicro())
	f.bucket.held[clipKey(start)] = true
	f.locked = lockedUploads{written.Add(-time.Hour), written.Add(time.Hour)}
}

// The bucket's age rule leaves a copy alone while it is under a hold, so the audio is still there to pay for.
func TestALockedCopyOutlivesTheAgeRule(t *testing.T) {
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
		"written before":       {age: 20 * day, change: func(f coverFixture) { f.locked.from = f.locked.until }, want: none},
		"written after":        {age: 20 * day, change: func(f coverFixture) { f.locked.until = f.locked.from }, want: none},
		"a day before its end": {age: 59*day - time.Hour, want: PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1}, lookups: 1},
		"on the last day":      {age: 59*day + time.Hour, want: none},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			f.lockCopy(1000, c.age)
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
		})
	}
}

// Other audio goes sooner, so it takes the owner's allowance first, however old the locked audio is.
func TestLockedAudioWaitsForTheRest(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expireThrough("owner", 2000)
	f.lockCopy(1000, 20*day)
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

// Audio that is gone is nothing to wait for.
func TestLockedAudioDoesNotWaitForAudioThatIsGone(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expireThrough("owner", 2000)
	f.lockCopy(1000, 20*day)
	f.bucket.changed[clipKey(2000)] = 0
	if got := f.release("one", fullCover, false); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 40, Reopened: 1, Gone: 1}) {
		t.Fatalf("release = %+v", got)
	}
}
