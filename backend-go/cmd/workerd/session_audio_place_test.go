package main

import (
	"crypto/sha256"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

// staged queues one session per name, the first with the oldest copy, all due before the catch-up cutoff.
func (f sessionAudioFixture) staged(names ...string) {
	f.t.Helper()
	for i, id := range names {
		f.seed("owner", id, id, 1)
		f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id=$2", f.now.Add(-time.Hour), id)
		f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id=$2", f.now.AddDate(0, 0, -13).Add(time.Duration(i)*time.Hour).UnixMicro(), id)
	}
}

func (f sessionAudioFixture) claims(s *sessionstore.Store, after time.Duration, limit int, want string) {
	f.t.Helper()
	targets, err := s.ClaimAudio(f.t.Context(), f.now.Add(after), limit, testAudioExclusions())
	ids := make([]string, 0, len(targets))
	for _, target := range targets {
		ids = append(ids, target.ID)
	}
	if got := strings.Join(ids, " "); err != nil || got != want {
		f.t.Fatalf("after %s claimed %q, want %q: %v", after, got, want, err)
	}
}

func newStagedFixture(t *testing.T, names ...string) sessionAudioFixture {
	t.Helper()
	f := newSessionAudioFixture(t)
	f.now = time.Date(2026, 12, 29, 12, 0, 0, 0, time.UTC)
	f.staged(names...)
	return f
}

// What a claim walked past stays out of sight for ten minutes at most, and another process never relies on it.
func TestAudioClaimFindsWhatComesBackBehindItsPlace(t *testing.T) {
	f := newStagedFixture(t, "a", "b", "c", "d", "e", "f")
	f.exec("UPDATE sessions SET audio_retry_at=NULL WHERE session_id IN ('a','b')")
	f.seed("other-owner", "listed", "listed", 1) // Never handed out, so the place doesn't wait for it.
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='listed'", f.now.Add(-time.Hour))
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id='listed'", f.now.AddDate(0, 0, -14).UnixMicro())
	f.claims(f.s, 0, 1, "c")
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id IN ('a','b')", f.now)
	f.claims(f.s, time.Minute, 1, "d")
	f.claims(sessionstore.New(f.pool, f.q), 2*time.Minute, 1, "a") // A restart begins with the oldest copy.
	f.claims(f.s, 10*time.Minute-time.Microsecond, 1, "e")
	f.claims(f.s, 10*time.Minute, 1, "b")
	f.claims(f.s, 11*time.Minute, 1, "f")
}

// An unanswered save comes back on time, although the claims in between have passed its copy.
func TestAudioClaimTakesARetryWhenItIsDue(t *testing.T) {
	f := newStagedFixture(t, "failed", "a", "b", "c")
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='failed'", f.now.Add(3*time.Minute))
	f.claims(f.s, 0, 1, "a")
	f.claims(f.s, 3*time.Minute-time.Microsecond, 1, "b")
	f.claims(f.s, 3*time.Minute, 1, "failed")
	f.claims(f.s, 4*time.Minute, 2, "c")
	f.claims(f.s, 15*time.Minute, 2, "a")
	f.claims(f.s, 18*time.Minute, 2, "failed b")
}

func TestAudioClaimPlaceStaysBeforeALockedSession(t *testing.T) {
	f := newStagedFixture(t, "a", "b", "c", "d")
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(t.Context(), "SELECT FROM sessions WHERE session_id='a' FOR UPDATE"); err != nil {
		t.Fatal(err)
	}
	f.claims(f.s, 0, 1, "b")
	f.claims(f.s, time.Second, 1, "c")
	if err = tx.Rollback(t.Context()); err != nil {
		t.Fatal(err)
	}
	f.claims(f.s, 2*time.Second, 2, "a d")
}

// Two processes with a place of their own empty the queue once, oldest copies first.
func TestAudioClaimPlacesOfTwoProcesses(t *testing.T) {
	names := make([]string, 40)
	for i := range names {
		names[i] = fmt.Sprintf("s%02d", i)
	}
	f := newStagedFixture(t, names...)
	f.exec("UPDATE sessions SET audio_retry_at=NULL WHERE session_id IN ('s00','s01','s07')")
	stores := []*sessionstore.Store{f.s, sessionstore.New(f.pool, f.q)}
	seen, batches := map[string]bool{}, make(chan []sessionstore.AudioTarget, 2)
	for round := range 8 {
		for _, s := range stores {
			go func() {
				targets, err := s.ClaimAudio(t.Context(), f.now.Add(time.Duration(round)*time.Second), 3, testAudioExclusions())
				if err != nil {
					t.Error(err)
				}
				batches <- targets
			}()
		}
		for range stores {
			last := ""
			for _, target := range <-batches {
				if seen[target.ID] || target.ID <= last {
					t.Errorf("round %d: %s after %q", round, target.ID, last)
				}
				seen[target.ID], last = true, target.ID
			}
		}
		if len(seen) != min(6*(round+1), 37) {
			t.Fatalf("round %d: %d sessions", round, len(seen))
		}
		for _, name := range names[2:min(6*(round+1), 40)] { // The oldest are never left behind.
			if !seen[name] && name != "s07" {
				t.Fatalf("round %d: %s waits", round, name)
			}
		}
	}
}

func TestAudioClaimPlaceEndsWithItsListAndCutoff(t *testing.T) {
	f := newStagedFixture(t, "a", "b", "c", "d")
	other := sessionstore.AudioLeaveOut{Recordings: testAudioExclusions().Owners}
	f.exec("UPDATE sessions SET audio_retry_at=NULL WHERE session_id='a'")
	f.claims(f.s, 0, 1, "b")
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='a'", f.now)
	if got, err := f.s.ClaimAudio(t.Context(), f.now.Add(time.Second), 1, other); err != nil || len(got) != 1 || got[0].ID != "a" {
		t.Fatal(got, err)
	}
	// From January 4 on the cutoff moves in steps of ten minutes.
	f.now = time.Date(2027, 1, 5, 12, 5, 0, 0, time.UTC)
	f.exec("UPDATE sessions SET audio_retry_at=NULL WHERE session_id='a'")
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='b'", f.now)
	f.claims(f.s, 0, 1, "b")
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='a'", f.now)
	f.claims(f.s, 4*time.Minute, 1, "c")
	f.claims(f.s, 5*time.Minute, 1, "a")
}

// Rounding the cutoff may only put a copy off until the next step: it is never counted as expiring before its time.
func TestAudioClaimRoundsTheCutoffTowardsLater(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.now = time.Date(2027, 1, 5, 12, 5, 0, 0, time.UTC)
	for i, id := range []string{"first", "second", "third", "edge"} { // Without an expiring copy the longest owed goes first.
		f.seed("owner", id, id, 1)
		f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id=$2", f.now.Add(time.Duration(i-4)*time.Hour), id)
		f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id=$2", f.now.Add(-time.Hour).UnixMicro(), id)
	}
	// Three days before its fourteen are over it is 12:02.
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id='edge'", time.Date(2026, 12, 25, 12, 2, 0, 0, time.UTC).UnixMicro())
	f.claims(f.s, -4*time.Minute, 1, "first")
	f.claims(f.s, 5*time.Minute-time.Microsecond, 1, "second")
	f.claims(f.s, 5*time.Minute, 1, "edge")
}

// The list is read by every claim, not only by one that walks from the oldest copy.
func TestAudioClaimNeverHandsOutWhoWasJustListed(t *testing.T) {
	f := newStagedFixture(t, "a", "b", "c", "d", "e")
	f.claims(f.s, 0, 1, "a")
	listed := testAudioExclusions()
	recording := sha256.Sum256([]byte("owner/c"))
	listed.Recordings = append(listed.Recordings, recording[:])
	if got, err := f.s.ClaimAudio(t.Context(), f.now.Add(time.Minute), 2, listed); err != nil || len(got) != 2 || got[0].ID != "b" || got[1].ID != "d" {
		t.Fatal(got, err)
	}
	owner := sha256.Sum256([]byte("owner"))
	listed.Owners = append(listed.Owners, owner[:])
	if got, err := f.s.ClaimAudio(t.Context(), f.now.Add(time.Minute+time.Second), 5, listed); err != nil || len(got) != 0 {
		t.Fatal(got, err)
	}
}

// More unanswered saves than one look returns: the place moves on only as far as it has seen.
func TestAudioClaimPassesManyRetries(t *testing.T) {
	names := make([]string, 70)
	for i := range names {
		names[i] = fmt.Sprintf("s%02d", i)
	}
	f := newStagedFixture(t, names...)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id<'s68'", f.now.Add(9*time.Minute))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='s66'", f.now.Add(time.Minute))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='s69'", f.now.Add(-2*time.Hour)) // Owed longest, but not the oldest copy.
	f.claims(f.s, 0, 1, "s68")
	f.claims(f.s, time.Second, 1, "s69")
	f.claims(f.s, 2*time.Second, 1, "")
	f.claims(f.s, time.Minute, 1, "s66")
	f.claims(f.s, 9*time.Minute, 2, "s00 s01")
}
