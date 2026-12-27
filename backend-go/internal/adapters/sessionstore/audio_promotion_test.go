package sessionstore

import (
	"crypto/sha256"
	"errors"
	"testing"
	"time"
)

func TestAudioMovesTheFirstToExpireInSmallSteps(t *testing.T) {
	s, _ := testStore(t)
	ctx := t.Context()
	now := time.Now().Truncate(time.Microsecond)
	due, from, before := now.Add(-7*time.Hour), now.AddDate(0, 0, -14), now.AddDate(0, 0, -9)
	const all = audioPromotionBatch + 1
	for _, sql := range []string{
		`INSERT INTO queue_tenants(uid) VALUES ('owner')`,
		`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_result_at,audio_retry_at)
			SELECT 'owner','s'||i,'c'||i,1,3,1,1,now(),now()-interval '7 hours' FROM generate_series(1,1001) i`,
		`INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,result,result_revision,object_uri,object_generation)
			SELECT 'owner','s'||i,encode(sha256(convert_to('k'||i,'UTF8')),'hex'),1,3,'complete','{}',1,'gs://bucket/'||i,
				(extract(epoch FROM now()-interval '10 days')*1000000)::bigint-i FROM generate_series(1,1001) i`,
	} {
		if _, err := s.pool.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
	}
	sum := sha256.Sum256([]byte("nobody"))
	list := AudioLeaveOut{Owners: [][]byte{sum[:]}}
	first, err := s.expiringAudio(ctx, now, from, before, 2, list)
	if err != nil || len(first) != 2 || first[0].id != "s1001" || first[1].id != "s1000" {
		t.Fatal(first, err)
	}
	// Claimed and deleted since the scan.
	if _, err = s.pool.Exec(ctx, `UPDATE sessions SET audio_retry_at=CASE session_id WHEN 's1001' THEN $1::timestamptz ELSE audio_retry_at END,
		deleted_at=CASE session_id WHEN 's1000' THEN $1 END WHERE session_id IN ('s1001','s1000')`, now.Add(AudioRetry)); err != nil {
		t.Fatal(err)
	}
	if n, moveErr := s.moveAudio(ctx, now, first); moveErr != nil || n != 0 {
		t.Fatal(n, moveErr)
	}
	if _, err = s.pool.Exec(ctx, `UPDATE sessions SET audio_retry_at=$1,deleted_at=NULL`, due); err != nil {
		t.Fatal(err)
	}
	if n, passErr := s.PromoteExpiringAudio(ctx, now, from, before, list); passErr != nil || n != all {
		t.Fatal(n, passErr)
	}
}

func TestNoAudioIsHandedOutWithoutALeaveOutList(t *testing.T) {
	s, now := &Store{}, time.Now() // No database: an empty list is refused before anything is read.
	if got, err := s.ClaimAudio(t.Context(), now, 4, AudioLeaveOut{}); !errors.Is(err, errNoLeaveOut) || got != nil {
		t.Fatal(got, err)
	}
	if n, err := s.PromoteExpiringAudio(t.Context(), now, now, now, AudioLeaveOut{}); !errors.Is(err, errNoLeaveOut) || n != 0 {
		t.Fatal(n, err)
	}
}
