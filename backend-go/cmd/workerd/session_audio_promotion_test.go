package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"log/slog"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

func TestAudioPromotion(t *testing.T) {
	f := newSessionAudioFixture(t)
	ctx := t.Context()
	from, before := f.now.Add(-14*24*time.Hour), f.now.Add(-9*24*time.Hour)
	old := before.Add(-time.Hour)
	for _, id := range []string{"old", "legacy", "held", "leased", "saved", "gone", "earlier", "edge", "absent", "dead", "mixed", "answerless"} {
		f.seed("owner", id, id, 2)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2", f.now.Add(-7*time.Hour), before)
	f.exec("UPDATE sessions SET deleted_at=$1 WHERE session_id='gone'", f.now)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='leased'", f.now.Add(time.Minute))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='answerless'", f.now.Add(-5*time.Hour))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='earlier'", old.Add(-time.Hour))
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE capture_start_s=104", old.UnixMicro())
	f.exec("UPDATE session_chunks SET object_generation=7,received_at=$1 WHERE session_id='legacy'", old.Add(-time.Minute))
	f.exec("UPDATE session_chunks SET object_generation=$1,received_at=$2 WHERE session_id='edge'", before.UnixMicro(), old)
	f.exec("UPDATE session_chunks SET object_generation=NULL,object_uri=NULL WHERE session_id='absent'")
	f.exec("UPDATE session_chunks SET metadata='{\"held_copy\":true}' WHERE session_id='held'")
	f.exec("UPDATE session_chunks SET audio_state='saved' WHERE session_id='saved'")
	// The bucket rule has deleted these.
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id='dead' OR session_id='mixed' AND capture_start_s=102", from.Add(-time.Hour).UnixMicro())
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id='mixed' AND capture_start_s=104", before.Add(-time.Minute).UnixMicro())
	promote := func(at time.Time, want int64) {
		t.Helper()
		if n, err := f.s.PromoteExpiringAudio(ctx, at, from, before, testAudioExclusions()); err != nil || n != want {
			t.Fatalf("promoted %d want %d: %v", n, want, err)
		}
	}
	promote(f.now, 3)
	promote(f.now, 0)
	for _, want := range []string{"earlier", "legacy", "old", "mixed"} {
		claims, err := f.s.ClaimAudio(ctx, f.now, 1, testAudioExclusions())
		if err != nil || len(claims) != 1 || claims[0].ID != want {
			t.Fatal(want, claims, err)
		}
	}
	// A save that never answers comes back to the front, but not every hour.
	promote(f.now.Add(sessionstore.AudioRetry), 0)
	promote(f.now.Add(sessionstore.AudioRetry+6*time.Hour), 6)
	if n, err := f.s.PromoteExpiringAudio(ctx, f.now, from, before, sessionstore.AudioLeaveOut{}); err == nil || n != 0 {
		t.Fatalf("promoted %d without a list: %v", n, err)
	}
}

// What the saver may not claim is not moved to the front, where every claim would check it first.
func TestAudioPromotionLeavesOutWhatNoClaimTakes(t *testing.T) {
	f := newSessionAudioFixture(t)
	for id, uid := range map[string]string{"listed-owner": "excluded", "listed-session": "owner", "listed-card": "owner", "refused": "refused", "allowed": "owner"} {
		f.seed(uid, id, "conv-"+id, 1)
	}
	due := f.now.Add(-7 * time.Hour)
	from, before := audioPromotionWindow(f.now)
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1", due)
	f.exec("UPDATE sessions SET conversation_id=NULL WHERE session_id='listed-session'")
	f.exec("UPDATE session_chunks SET object_generation=$1", before.Add(-time.Hour).UnixMicro())
	f.exec("INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('refused',now(),1,'token',true,false)")
	digest := func(key string) []byte { sum := sha256.Sum256([]byte(key)); return sum[:] }
	list := sessionstore.AudioLeaveOut{Owners: [][]byte{digest("excluded")}, Recordings: [][]byte{digest("owner/listed-session"), digest("owner/conv-listed-card")}}
	if n, err := f.s.PromoteExpiringAudio(t.Context(), f.now, from, before, list); err != nil || n != 1 {
		t.Fatalf("promoted %d: %v", n, err)
	}
	rows, err := f.pool.Query(t.Context(), "SELECT session_id FROM sessions WHERE audio_retry_at<$1", due)
	if err != nil {
		t.Fatal(err)
	}
	if moved, err := pgx.CollectRows(rows, pgx.RowTo[string]); err != nil || len(moved) != 1 || moved[0] != "allowed" {
		t.Fatal(moved, err)
	}
}

// Another transaction holds the session, as a publication or a deletion does.
func TestAudioPromotionWaitsForNobody(t *testing.T) {
	f := newSessionAudioFixture(t)
	from, before := audioPromotionWindow(f.now)
	f.seed("owner", "held", "held", 1)
	f.seed("owner", "free", "free", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now.Add(-7*time.Hour))
	f.exec("UPDATE session_chunks SET object_generation=$1", before.Add(-time.Hour).UnixMicro())
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	tx, err := f.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if e := tx.Rollback(t.Context()); e != nil && !errors.Is(e, pgx.ErrTxClosed) {
			t.Error(e)
		}
	}()
	if _, err = tx.Exec(ctx, "UPDATE sessions SET audio_retry_at=$1 WHERE session_id='held'", f.now.Add(sessionstore.AudioRetry)); err != nil {
		t.Fatal(err)
	}
	if n, passErr := f.s.PromoteExpiringAudio(ctx, f.now, from, before, testAudioExclusions()); passErr != nil || n != 1 {
		t.Fatal(n, passErr)
	}
	if err = tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	if claims, claimErr := f.s.ClaimAudio(ctx, f.now, 2, testAudioExclusions()); claimErr != nil || len(claims) != 1 || claims[0].ID != "free" {
		t.Fatal(claims, claimErr)
	}
}

func TestAudioPromotionLeaderAndCounters(t *testing.T) {
	f := newSessionAudioFixture(t)
	_, before := audioPromotionWindow(f.now)
	f.seed("owner", "old", "old", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now.Add(-7*time.Hour))
	f.exec("UPDATE session_chunks SET object_generation=$1", before.Add(-time.Hour).UnixMicro())
	ctx := t.Context()
	dsn := f.pool.Config().ConnString()
	a, b := &leader{dsn: dsn}, &leader{dsn: dsn}
	defer a.Close(ctx)
	defer b.Close(ctx)
	reg := prometheus.NewRegistry()
	s := sessionRuntime{store: f.s, ages: newAgeCollector(f.s, b, 3), audio: newAudioTasks(reg, nil)}
	s.ages.now = func() time.Time { return f.now }
	s.audioList = testAudioList(t, f.now)
	if !a.Acquire(ctx) || s.promoteAudio(ctx) != nil {
		t.Fatal("leader setup")
	}
	if !strings.Contains(scrape(t, metricsHandler(reg)), "omi_go_batch_session_audio_promoted_total 0") {
		t.Fatal("follower promoted")
	}
	a.Close(ctx)
	fresh := audioFile(f.now, audioEntry("u", "other-owner"))
	replaceAudioFile(t, s.audioList.path, audioFile(f.now.Add(-37*time.Hour), audioEntry("u", "other-owner")))
	if err := s.promoteAudio(ctx); err != nil || strings.Contains(scrape(t, metricsHandler(reg)), "omi_go_batch_session_audio_promoted_total 1") {
		t.Fatal("promoted with a stale list", err)
	}
	replaceAudioFile(t, s.audioList.path, fresh)
	// The first pass runs as soon as workerd starts, and only where the saver may claim.
	for _, pull := range []bool{false, true} {
		run, stop := context.WithTimeout(ctx, 10*time.Second)
		var group sync.WaitGroup
		f.s.AudioPull = pull
		s.startAudio(run, slog.New(slog.DiscardHandler), &group)
		for pull && !strings.Contains(scrape(t, metricsHandler(reg)), "omi_go_batch_session_audio_promoted_total 1") && run.Err() == nil {
			time.Sleep(5 * time.Millisecond)
		}
		stop()
		group.Wait()
		if got := strings.Contains(scrape(t, metricsHandler(reg)), "omi_go_batch_session_audio_promoted_total 1"); got != pull {
			t.Fatalf("pull %t: promoted at the start = %t", pull, got)
		}
	}
	f.exec("ALTER TABLE session_chunks RENAME COLUMN object_generation TO unavailable")
	if s.promoteAudio(ctx) == nil {
		t.Fatal("wanted a failed pass")
	}
	body := scrape(t, metricsHandler(reg))
	if !strings.Contains(body, "omi_go_batch_session_audio_promoted_total 1") || !strings.Contains(body, "omi_go_batch_session_audio_promotion_failures_total 1") {
		t.Fatal(body)
	}
	if claims, err := f.s.ClaimAudio(ctx, f.now, 1, testAudioExclusions()); err != nil || len(claims) != 1 {
		t.Fatal(claims, err)
	}
}

func TestAudioPromotionPreservesFreshShare(t *testing.T) {
	f := newSessionAudioFixture(t)
	for i := range 128 {
		id := strconv.Itoa(i)
		f.seed("owner", id, id, 1)
	}
	from, before := audioPromotionWindow(f.now)
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1", f.now.Add(-7*time.Hour))
	old := before.Add(-time.Hour)
	f.exec("UPDATE sessions SET last_result_at=$1 WHERE session_id::int<64", old)
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id::int<64", old.UnixMicro())
	if n, err := f.s.PromoteExpiringAudio(t.Context(), f.now, from, before, testAudioExclusions()); err != nil || n != 64 {
		t.Fatal(n, err)
	}
	claims, err := f.s.ClaimAudio(t.Context(), f.now, 64, testAudioExclusions())
	if err != nil || len(claims) != 64 {
		t.Fatal(len(claims), err)
	}
	fresh := 0
	for _, claim := range claims {
		if claim.Published.After(old) {
			fresh++
		}
	}
	if fresh != 48 {
		t.Fatalf("fresh = %d, want 48", fresh)
	}
}

// A merge moved the conversation, and the list names the one that is left.
func TestAudioPromotionWindow(t *testing.T) {
	for day, want := range map[time.Time][2]int{time.Date(2026, 12, 29, 12, 0, 0, 0, time.UTC): {21, 9}, time.Date(2027, 1, 27, 0, 0, 0, 0, time.UTC): {7, 2}} {
		if from, before := audioPromotionWindow(day); !from.Equal(day.AddDate(0, 0, -want[0])) || !before.Equal(day.AddDate(0, 0, -want[1])) {
			t.Fatal(day, from, before)
		}
	}
}
