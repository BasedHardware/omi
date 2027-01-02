package sessionstore

import (
	"errors"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// #24335: a phone can discard its WAL on "completed". A successful sibling
// cannot acknowledge the upload while the only other chunk is still parked.
func TestPastLossHeldSiblingKeepsPhoneCustody(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	if err := q.HoldCondition(ctx, "owner", queue.Entitlement, 1); err != nil {
		t.Fatal(err)
	}
	err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		a := sc.Admitting()
		held := addFundedChunk(t, s, a, 100, session.GPU, session.PlatformFunded)
		active := addFundedChunk(t, s, a, 102, session.GPU, session.BYOKFunded)
		const handle = "mixed-custody"
		if _, _, err := s.AdmitUpload(ctx, a, handle, []session.Chunk{held, active}, session.UploadDetails{Files: 2, Lane: "fresh"}); err != nil {
			return err
		}
		leases, err := s.Claim(ctx, session.GPU, 2, 10, time.Minute)
		if err != nil || len(leases) != 1 || leases[0].Chunk.Key != active.Key {
			t.Fatalf("active sibling claim: %+v, %v", leases, err)
		}
		token := leases[0].Reservation()
		ok, err := s.Authorize(ctx, a, active.Key, token)
		if err != nil || !ok {
			t.Fatalf("authorize: %t, %v", ok, err)
		}
		ok, err = s.Settle(ctx, a, active.Key, token, session.Result{})
		if err != nil || !ok {
			t.Fatalf("settle: %t, %v", ok, err)
		}
		got, err := s.Status(ctx, a, handle)
		if err != nil || got.Status != "processing" || got.Processed != 1 || got.Total != 2 ||
			got.Successful != 1 || got.Result != nil || got.Reason != "allowance_held" || got.PollAfter <= 0 {
			t.Fatalf("partly held poll: %+v, %v", got, err)
		}
		finished, err := s.Finished(ctx, []Upload{{UID: "owner", Handle: handle}})
		if err != nil || len(finished) != 0 {
			t.Fatalf("premature terminal wake: %+v, %v", finished, err)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

// #22805: a failed pull used to strand the leases it had already taken.
func TestPastLossFailedPackLeavesEveryChunkClaimable(t *testing.T) {
	t.Parallel()
	s, q := testStore(t)
	ctx := t.Context()
	if err := q.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		addComputeChunk(t, s, sc.Admitting(), 100, session.GPU)
		addComputeChunk(t, s, sc.Admitting(), 102, session.GPU)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `ALTER TABLE session_chunks ADD CONSTRAINT reject_second
		CHECK (capture_start_s <> 102 OR state <> 'reserved')`); err != nil {
		t.Fatal(err)
	}
	_, err := s.Claim(ctx, session.GPU, 2, 10, time.Minute)
	var failure *pgconn.PgError
	if !errors.As(err, &failure) || failure.ConstraintName != "reject_second" {
		t.Fatalf("want injected pack failure, got %v", err)
	}
	if _, err = s.pool.Exec(ctx, "ALTER TABLE session_chunks DROP CONSTRAINT reject_second"); err != nil {
		t.Fatal(err)
	}
	got, err := s.Claim(ctx, session.GPU, 2, 10, time.Minute)
	if err != nil || len(got) != 2 || got[0].Chunk.CaptureStart != 100 || got[1].Chunk.CaptureStart != 102 ||
		got[0].Attempt != 1 || got[1].Attempt != 1 {
		t.Fatalf("immediate reclaim: %+v, %v", got, err)
	}
}
