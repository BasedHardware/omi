package sessionstore

import (
	"crypto/sha256"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestPackedClaimAndOnePaidGrantAfterLostResponse(t *testing.T) {
	s, q := testStore(t)
	ctx := t.Context()
	setupErr := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		for _, capture := range []float64{103, 100, 3000} {
			key := session.Key("owner", capture, sha256.Sum256([]byte("clip")))
			c := session.Chunk{UID: "owner", Key: key, CaptureStart: capture, CaptureEnd: capture + 1,
				State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}}
			if _, _, err := s.Admit(ctx, sc.Admitting(), c); err != nil {
				return err
			}
		}
		return nil
	})
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	claims, setupErr := s.Claim(ctx, session.GPU, 4, 10, time.Minute)
	if setupErr != nil || len(claims) != 2 || claims[0].Chunk.CaptureStart != 100 || claims[1].Chunk.CaptureStart != 103 {
		t.Fatalf("packed claims: %+v %v", claims, setupErr)
	}
	setupErr = q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		claim := claims[1]
		a, key, token := sc.Admitting(), claim.Chunk.Key, claim.Reservation()
		if granted, err := s.Authorize(ctx, a, key, token); err != nil || !granted {
			t.Fatalf("initial grant: %t %v", granted, err)
		}
		if granted, err := s.Authorize(ctx, a, key, token); err != nil || granted {
			t.Fatalf("lost response retried: %t %v", granted, err)
		}
		if released, err := s.Release(ctx, a, key, token, 0); err != nil || released {
			t.Fatalf("release after paid boundary: %t %v", released, err)
		}
		if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET lease_until=clock_timestamp() WHERE chunk_key=$1", key); err != nil {
			return err
		}
		more, err := s.Claim(ctx, session.GPU, 4, 10, time.Minute)
		if err != nil || len(more) != 1 || more[0].Chunk.CaptureStart != 3000 {
			t.Fatalf("expired grant claimed again: %+v %v", more, err)
		}
		result := session.Result{SpeechSeconds: .75, Paid: true, Payload: []byte(`{"speech_seconds":0.75}`)}
		for i := range 2 {
			changed, err := s.Settle(ctx, a, key, token, result)
			if err != nil || changed != (i == 0) {
				t.Fatalf("settle %d: %t %v", i, changed, err)
			}
		}
		return nil
	})
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	var seconds float64
	var calls, revision int
	setupErr = s.pool.QueryRow(ctx, `SELECT u.speech_seconds,u.paid_calls,s.revision FROM owner_usage u
		JOIN sessions s USING(uid) WHERE u.uid='owner' AND s.session_id=$1`, claims[0].Chunk.SessionID).
		Scan(&seconds, &calls, &revision)
	if setupErr != nil || seconds != .75 || calls != 1 || revision != 1 {
		t.Fatalf("usage and revision: %v %d %d %v", seconds, calls, revision, setupErr)
	}
}
