package sessionstore

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestComputeLeaseExpiresWhileWaitingForRow(t *testing.T) {
	s, q := testStore(t)
	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		c := addComputeChunk(t, s, a, 100, session.GPU)
		held, claimErr := s.Claim(ctx, session.GPU, 1, 10, time.Second)
		if claimErr != nil || len(held) != 1 {
			t.Fatalf("claim: %+v %v", held, claimErr)
		}
		token := held[0].Reservation()
		result := make(chan error, 1)
		lockErr := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
			if _, err := tx.Exec(ctx, "SELECT chunk_key FROM session_chunks FOR UPDATE"); err != nil {
				return err
			}
			go func() {
				ok, err := s.Authorize(ctx, a, c.Key, token)
				if ok {
					err = errors.New("granted expired lease")
				}
				result <- err
			}()
			waitForRowLock(ctx, t, s)
			_, err := tx.Exec(ctx, "SELECT pg_sleep(greatest(0,extract(epoch FROM lease_until-clock_timestamp()))) FROM session_chunks")
			return err
		})
		if lockErr != nil {
			return lockErr
		}
		if err := <-result; err != nil {
			return err
		}
		next, err := s.Claim(ctx, session.GPU, 1, 10, time.Minute)
		if err != nil || len(next) != 1 || next[0].Reservation() == token {
			t.Fatalf("reclaim: %+v %v", next, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}
