package sessionstore

import (
	"context"
	"crypto/sha256"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A close and a chunk joining the same drained session wait on one row lock.
// Whichever commits first, the session stays open for the chunk.
func TestEmptyCloseNeverHidesAJoiningChunk(t *testing.T) {
	t.Parallel()
	joining := session.Chunk{UID: "owner", Key: session.Key("owner", 101, sha256.Sum256([]byte("joining"))),
		CaptureStart: 101, CaptureEnd: 102, State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/b", Generation: 8}}
	for _, tc := range []struct {
		name            string
		joinFirst, live bool
	}{{"join commits first", true, false}, {"close commits first", false, false}, {"live close commits first", false, true}} {
		joinFirst, live := tc.joinFirst, tc.live
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			s, q := testStore(t)
			ctx := t.Context()
			err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
				a := sc.Admitting()
				id := addComputeChunk(t, s, a, 100, session.GPU).SessionID
				if _, err := s.pool.Exec(ctx, "UPDATE session_chunks SET state='failed',settled_at=now()"); err != nil {
					return err
				}
				waiter := make(chan error, 1)
				err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
					if joinFirst {
						_, _, err := s.admitChunk(ctx, tx, "joining", joining, session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.ExternalUpload})
						go func() { waiter <- s.discardEmpty(ctx, a, id, deletedInitWriter{}) }()
						waitForRowLock(ctx, t, s)
						return err
					}
					_, err := tx.Exec(ctx, "UPDATE sessions SET empty_at=now(),initialize_started_at=now(),live=$1", live)
					go func() {
						_, _, admitErr := s.Admit(ctx, a, joining)
						waiter <- admitErr
					}()
					waitForRowLock(ctx, t, s)
					return err
				})
				if err != nil {
					return err
				}
				return <-waiter
			})
			if err != nil {
				t.Fatal(err)
			}
			var sessions, open int
			if err := s.pool.QueryRow(ctx, "SELECT count(*),count(*) FILTER (WHERE empty_at IS NULL AND (initialize_started_at IS NOT NULL)=live) FROM sessions").Scan(&sessions, &open); err != nil || sessions != 1 || open != 1 {
				t.Fatalf("closed over a joining chunk: %d of %d open, %v", open, sessions, err)
			}
		})
	}
}

func waitForRowLock(ctx context.Context, t *testing.T, s *Store) {
	t.Helper()
	for deadline := time.Now().Add(10 * time.Second); time.Now().Before(deadline); time.Sleep(10 * time.Millisecond) {
		var waiting bool
		if err := s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT FROM pg_stat_activity
			WHERE datname=current_database() AND wait_event_type='Lock' AND wait_event IN ('transactionid','tuple'))`).Scan(&waiting); err != nil {
			t.Error(err)
			return
		}
		if waiting {
			return
		}
	}
	t.Error("nothing waited for the session row")
}
