package sessionstore

import (
	"context"
	"crypto/sha256"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type deletedInitWriter struct{}

func (deletedInitWriter) Initialize(context.Context, queue.Admitting, session.Session) (session.Conversation, error) {
	return session.Conversation{}, session.ErrDeleted
}

func (deletedInitWriter) Flush(context.Context, queue.Admitting, session.Session, []session.Chunk) error {
	return session.ErrDeleted
}

func TestSealEpochSettlesOrphanedDeletedSessionChunks(t *testing.T) {
	t.Parallel()
	t.Run("initialize_deleted_settles_pending_chunk", func(t *testing.T) {
		t.Parallel()
		s, q := testStore(t)
		ctx := t.Context()
		const uid = "init-deleted"
		var sid string
		err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			in := session.Chunk{
				UID: uid, Key: session.Key(uid, 100, sha256.Sum256([]byte("clip"))),
				CaptureStart: 100, CaptureEnd: 111, State: session.Pending, Route: session.GPU,
				Metadata: []byte(`{"conversation_id":"missing-target"}`),
				Object:   session.ObjectRef{URI: "gs://test/a", Generation: 7},
			}
			row, _, admitErr := s.Admit(ctx, sc.Admitting(), in)
			if admitErr != nil {
				return admitErr
			}
			sid = row.SessionID
			return s.Publish(ctx, sc.Admitting(), sid, time.Now(), deletedInitWriter{})
		})
		if err != nil {
			t.Fatalf("publish deleted init: %v", err)
		}
		var state string
		var deleted, settled bool
		err = s.pool.QueryRow(ctx, `SELECT c.state, s.deleted_at IS NOT NULL, c.settled_at IS NOT NULL
			FROM session_chunks c JOIN sessions s USING(uid,session_id)
			WHERE c.uid=$1 AND c.session_id=$2`, uid, sid).Scan(&state, &deleted, &settled)
		if err != nil || !deleted || state != string(session.Failed) || !settled {
			t.Fatalf("state=%q deleted=%t settled=%t err=%v", state, deleted, settled, err)
		}
		if drained, err := s.SealEpoch(ctx, uid, 1); err != nil || !drained {
			t.Fatalf("seal after deleted init: drained=%t err=%v", drained, err)
		}
	})

	t.Run("legacy_orphaned_deleted_chunks_settled_on_seal", func(t *testing.T) {
		t.Parallel()
		s, q := testStore(t)
		ctx := t.Context()
		const uid = "legacy-deleted"
		var sid string
		var k1, k2 session.IdempotencyKey
		err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			c1 := addComputeChunk(t, s, sc.Admitting(), 100, session.GPU)
			c2 := addComputeChunk(t, s, sc.Admitting(), 110, session.GPU)
			sid, k1, k2 = c1.SessionID, c1.Key, c2.Key
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
		claims, err := s.Claim(ctx, session.GPU, 1, 100, time.Minute)
		if err != nil || len(claims) != 1 || claims[0].Chunk.Key != k1 {
			t.Fatalf("claim k1: %+v %v", claims, err)
		}
		// Simulate pre-fix state: session tombstoned while k1 has an expired
		// unauthorized lease and k2 is still pending.
		if _, err := s.pool.Exec(ctx, `UPDATE sessions SET deleted_at=clock_timestamp() WHERE uid=$1 AND session_id=$2`,
			uid, sid); err != nil {
			t.Fatal(err)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_chunks SET lease_until=clock_timestamp()-interval '1 minute' WHERE uid=$1 AND chunk_key=$2`,
			uid, k1); err != nil {
			t.Fatal(err)
		}
		if drained, err := s.SealEpoch(ctx, uid, 1); err != nil || !drained {
			t.Fatalf("seal orphaned deleted chunks: drained=%t err=%v", drained, err)
		}
		var failed int
		if err := s.pool.QueryRow(ctx, `SELECT count(*) FROM session_chunks
			WHERE uid=$1 AND chunk_key IN ($2,$3) AND state='failed' AND lease_until IS NULL AND settled_at IS NOT NULL`,
			uid, k1, k2).Scan(&failed); err != nil || failed != 2 {
			t.Fatalf("failed=%d err=%v", failed, err)
		}
	})

	t.Run("active_and_authorized_reservations_gate_seal_and_release_fails_deleted", func(t *testing.T) {
		t.Parallel()
		s, q := testStore(t)
		ctx := t.Context()
		const uid = "active-deleted"
		var sid string
		err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			c1 := addComputeChunk(t, s, sc.Admitting(), 100, session.GPU)
			_ = addComputeChunk(t, s, sc.Admitting(), 105, session.GPU)
			sid = c1.SessionID
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
		claims, err := s.Claim(ctx, session.GPU, 4, 100, time.Minute)
		if err != nil || len(claims) != 2 {
			t.Fatalf("claim both: %+v %v", claims, err)
		}
		authClaim, unauthClaim := claims[0], claims[1]
		err = q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			granted, authErr := s.Authorize(ctx, sc.Admitting(), authClaim.Chunk.Key, authClaim.Reservation())
			if authErr != nil || !granted {
				t.Fatalf("authorize: granted=%t err=%v", granted, authErr)
			}
			return s.Publish(ctx, sc.Admitting(), sid, time.Now(), deletedInitWriter{})
		})
		if err != nil {
			t.Fatalf("publish deleted: %v", err)
		}
		// Both leases are still open (one authorized, one unexpired unauthorized).
		if drained, sealErr := s.SealEpoch(ctx, uid, 1); sealErr != nil || drained {
			t.Fatalf("seal with open leases: drained=%t err=%v", drained, sealErr)
		}
		// Releasing an unauthorized lease on a deleted session settles it directly to failed.
		err = q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			released, relErr := s.Release(ctx, sc.Admitting(), unauthClaim.Chunk.Key, unauthClaim.Reservation(), time.Second)
			if relErr != nil || !released {
				t.Fatalf("release deleted: released=%t err=%v", released, relErr)
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
		var relState string
		var relSettled bool
		if queryErr := s.pool.QueryRow(ctx, `SELECT state, settled_at IS NOT NULL FROM session_chunks WHERE uid=$1 AND chunk_key=$2`,
			uid, unauthClaim.Chunk.Key).Scan(&relState, &relSettled); queryErr != nil || relState != string(session.Failed) || !relSettled {
			t.Fatalf("released deleted chunk: state=%q settled=%t err=%v", relState, relSettled, queryErr)
		}
		// The authorized lease still keeps the epoch undrained until it settles.
		if drained, sealErr := s.SealEpoch(ctx, uid, 1); sealErr != nil || drained {
			t.Fatalf("seal with authorized lease: drained=%t err=%v", drained, sealErr)
		}
		err = q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			changed, setErr := s.Settle(ctx, sc.Admitting(), authClaim.Chunk.Key, authClaim.Reservation(),
				session.Result{SpeechSeconds: 1, Paid: true, Payload: []byte(`{"speech_seconds":1}`)})
			if setErr != nil || !changed {
				t.Fatalf("settle authorized: changed=%t err=%v", changed, setErr)
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
		if drained, sealErr := s.SealEpoch(ctx, uid, 1); sealErr != nil || !drained {
			t.Fatalf("seal after authorized settle: drained=%t err=%v", drained, sealErr)
		}
	})

	t.Run("unfinished_privacy_purge_gates_seal", func(t *testing.T) {
		t.Parallel()
		s, _ := testStore(t)
		ctx := t.Context()
		const uid = "purging-owner"
		if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ($1)`, uid); err != nil {
			t.Fatal(err)
		}
		if _, err := s.pool.Exec(ctx, `INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ($1,'conv-1')`, uid); err != nil {
			t.Fatal(err)
		}
		if drained, err := s.SealEpoch(ctx, uid, 1); err != nil || drained {
			t.Fatalf("seal while purge pending: drained=%t err=%v", drained, err)
		}
		if _, err := s.pool.Exec(ctx, `UPDATE session_privacy_purges SET finished_at=clock_timestamp() WHERE uid=$1`, uid); err != nil {
			t.Fatal(err)
		}
		if drained, err := s.SealEpoch(ctx, uid, 1); err != nil || !drained {
			t.Fatalf("seal after purge finished: drained=%t err=%v", drained, err)
		}
	})

	t.Run("release_on_live_session_still_reopens_pending", func(t *testing.T) {
		t.Parallel()
		s, q := testStore(t)
		ctx := t.Context()
		const uid = "live-release"
		err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			_ = addComputeChunk(t, s, sc.Admitting(), 100, session.GPU)
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
		claims, err := s.Claim(ctx, session.GPU, 1, 100, time.Minute)
		if err != nil || len(claims) != 1 {
			t.Fatalf("claim live: %+v %v", claims, err)
		}
		err = q.Tenant(ctx, uid, func(sc *queue.Scope) error {
			released, relErr := s.Release(ctx, sc.Admitting(), claims[0].Chunk.Key, claims[0].Reservation(), 0)
			if relErr != nil || !released {
				t.Fatalf("release live: released=%t err=%v", released, relErr)
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
		var state string
		var settled bool
		if err := s.pool.QueryRow(ctx, `SELECT state, settled_at IS NOT NULL FROM session_chunks WHERE uid=$1 AND chunk_key=$2`,
			uid, claims[0].Chunk.Key).Scan(&state, &settled); err != nil || state != string(session.Pending) || settled {
			t.Fatalf("live released chunk: state=%q settled=%t err=%v", state, settled, err)
		}
	})
}

func TestPL1198DeletedSessionDoesNotBlockLiveSibling(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	const uid = "mixed-handback"
	var dead, live session.Chunk
	if err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		dead = addComputeChunk(t, s, sc.Admitting(), 100, session.GPU)
		live = addComputeChunk(t, s, sc.Admitting(), 4000, session.GPU)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if dead.SessionID == live.SessionID {
		t.Fatal("expected two independent sessions for the same owner")
	}

	// Recreate an older tombstone that left an unclaimable chunk pending.
	if _, err := s.pool.Exec(ctx, `UPDATE sessions SET deleted_at=clock_timestamp()
		WHERE uid=$1 AND session_id=$2`, uid, dead.SessionID); err != nil {
		t.Fatal(err)
	}
	if drained, err := s.SealEpoch(ctx, uid, 1); err != nil || drained {
		t.Fatalf("seal with live work: drained=%t err=%v", drained, err)
	}

	claims, err := s.Claim(ctx, session.GPU, 2, 100, time.Minute)
	if err != nil || len(claims) != 1 || claims[0].Chunk.Key != live.Key {
		t.Fatalf("expected only the live sibling to claim: %+v err=%v", claims, err)
	}
	if drained, err := s.SealEpoch(ctx, uid, 1); err != nil || drained {
		t.Fatalf("replayed seal with live reservation: drained=%t err=%v", drained, err)
	}

	if err := q.Tenant(ctx, uid, func(sc *queue.Scope) error {
		a := sc.Admitting()
		token := claims[0].Reservation()
		if granted, err := s.Authorize(ctx, a, live.Key, token); err != nil || !granted {
			t.Fatalf("authorize live sibling: granted=%t err=%v", granted, err)
		}
		if changed, err := s.Settle(ctx, a, live.Key, token, session.Result{}); err != nil || !changed {
			t.Fatalf("settle live sibling: changed=%t err=%v", changed, err)
		}
		// A silent result with no conversation has no external publication work.
		return s.Publish(ctx, a, live.SessionID, time.Now(), nil)
	}); err != nil {
		t.Fatal(err)
	}

	for range 2 {
		if drained, err := s.SealEpoch(ctx, uid, 1); err != nil || !drained {
			t.Fatalf("seal after live sibling finishes: drained=%t err=%v", drained, err)
		}
	}
	if claims, err := s.Claim(ctx, session.GPU, 2, 100, time.Minute); err != nil || len(claims) != 0 {
		t.Fatalf("settled work became claimable: %+v err=%v", claims, err)
	}

	var terminal bool
	if err := s.pool.QueryRow(ctx, `SELECT c.state='failed' AND c.settled_at IS NOT NULL
		AND c.lease_until IS NULL AND s.deleted_at IS NOT NULL
		FROM session_chunks c JOIN sessions s USING(uid,session_id)
		WHERE c.uid=$1 AND c.chunk_key=$2`, uid, dead.Key).Scan(&terminal); err != nil || !terminal {
		t.Fatalf("deleted work lost terminal settlement: terminal=%t err=%v", terminal, err)
	}
}
