// Package shadowsink stores batch shadow evidence in the queue's Postgres database.
package shadowsink

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"sync/atomic"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit/shadow"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var (
	_ batchunit.Results  = (*Sink)(nil)
	_ batchunit.Observer = (*Sink)(nil)
	_ shadow.Sink        = (*Sink)(nil)

	errErasing  = errors.New("shadowsink: tenant barrier busy")
	errConflict = errors.New("shadowsink: unit already has a result from another operation")
)

const (
	// CauseResultConflict is a deterministic write failure for a different operation.
	CauseResultConflict queue.Cause = "batch_shadow_result_conflict"
	// CauseStoreUnavailable records a transient write failure.
	CauseStoreUnavailable queue.Cause = "batch_shadow_store_unavailable"
	// CauseStoreRejected records an invalid or erased result write.
	CauseStoreRejected queue.Cause = "batch_shadow_store_rejected"
)

// Causes lists the sink's outcomes for batchunit.Declaration.
func Causes() []queue.Cause {
	return []queue.Cause{CauseResultConflict, CauseStoreUnavailable, CauseStoreRejected}
}

// Sink writes to the database and schema where the queue is installed. Use a separate
// pool from the queue's pinned guard sessions.
type Sink struct {
	pool        *pgxpool.Pool
	clock       clock.Clock
	admissions  [2]atomic.Int64
	transcripts [2]atomic.Int64
}

// New uses a caller-owned Postgres pool and clock.
func New(pool *pgxpool.Pool, c clock.Clock) *Sink { return &Sink{pool: pool, clock: c} }

// Put stores only a SHA-256 digest of the supplied text and returns a receipt for the
// first write. Even a replay has to pass the tenant fence.
func (s *Sink) Put(ctx context.Context, g queue.Guarded, req batchunit.Request, t batchunit.Transcript) (batchunit.Receipt, error) {
	if err := g.Err(); err != nil {
		return batchunit.Receipt{}, err
	}
	if g.Tenant() != req.Owner || req.Owner == "" || req.Operation == "" || req.UnitID == "" {
		return batchunit.Receipt{}, queue.Classify(batchunit.ErrInvalid, queue.Fail(CauseStoreRejected))
	}

	digest := sha256.Sum256([]byte(t.Text))
	err := s.fenced(ctx, req.Owner, func(tx pgx.Tx) error {
		if err := ensureTenant(ctx, tx, req.Owner); err != nil {
			return err
		}
		return putResult(ctx, tx, req, digest[:], s.clock.Now())
	})
	switch {
	case err == nil:
		return batchunit.Receipt{Operation: req.Operation, Result: "shadow:" + req.Operation}, nil
	case errors.Is(err, queue.ErrLease), errors.Is(err, context.Canceled):
		return batchunit.Receipt{}, err
	case errors.Is(err, errConflict):
		return batchunit.Receipt{}, queue.Classify(err, queue.Fail(CauseResultConflict))
	case errors.Is(err, queue.ErrErased):
		return batchunit.Receipt{}, queue.Classify(err, queue.Fail(CauseStoreRejected))
	default:
		return batchunit.Receipt{}, queue.Classify(err, queue.Retry(CauseStoreUnavailable, 0))
	}
}

func putResult(ctx context.Context, tx pgx.Tx, req batchunit.Request, digest []byte, at time.Time) error {
	tag, err := tx.Exec(ctx, `
		INSERT INTO shadow_go_decisions (owner, unit, operation, result_digest, decision, cause, done_at)
		VALUES ($1,$2,$3,$4,'stored',$5,$6) ON CONFLICT (owner, unit) DO NOTHING`,
		req.Owner, req.UnitID, req.Operation, digest, queue.CauseNone, at)
	if err != nil {
		return dbError("insert result digest", err)
	}
	if tag.RowsAffected() != 0 {
		return nil
	}
	var operation string
	err = tx.QueryRow(ctx, "SELECT operation FROM shadow_go_decisions WHERE owner=$1 AND unit=$2",
		req.Owner, req.UnitID).Scan(&operation)
	if err != nil {
		return dbError("read first result operation", err)
	}
	if operation != req.Operation {
		return errConflict
	}
	return nil
}

func (s *Sink) fenced(ctx context.Context, owner string, fn func(pgx.Tx) error) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		// Keep the tombstone read in a fresh snapshot after acquiring the lock.
		if _, err := tx.Exec(ctx, "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"); err != nil {
			return dbError("set sink isolation", err)
		}
		var locked bool
		// Match queue_acquire_tenant's lock namespace. A try-lock avoids waiting
		// behind an eraser that is itself waiting for the caller's outer guard.
		err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared(hashtextextended($1,447119))", owner).Scan(&locked)
		if err != nil {
			return dbError("acquire sink tenant barrier", err)
		}
		if !locked {
			return errErasing
		}
		var erased bool
		// Same salted tombstone key as queue_acquire_tenant (queue migration 002).
		err = tx.QueryRow(ctx, `
			SELECT EXISTS (SELECT 1 FROM queue_erasure
				WHERE tenant_hash=sha256(erasure_salt || convert_to($1,'UTF8')))
			FROM queue_settings WHERE singleton`, owner).Scan(&erased)
		if err != nil {
			return dbError("read queue tombstone", err)
		}
		if erased {
			return queue.ErrErased
		}
		return fn(tx)
	})
}

func ensureTenant(ctx context.Context, tx pgx.Tx, owner string) error {
	// Admission evidence or a cursor can precede the owner's first queue job.
	_, err := tx.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", owner)
	if err != nil {
		return dbError("ensure shadow tenant", err)
	}
	return nil
}

func (s *Sink) admitting(ctx context.Context, a queue.Admitting, owner string, fn func(pgx.Tx) error) error {
	if err := a.Err(); err != nil {
		return err
	}
	if owner == "" || a.Tenant() != owner {
		return queue.ErrState
	}
	return s.fenced(ctx, owner, fn)
}

// Admitted increments an in-process counter without doing I/O.
func (s *Sink) Admitted(replay bool) { bump(&s.admissions, replay) }

// Transcribed increments an in-process counter without doing I/O.
func (s *Sink) Transcribed(reused bool) { bump(&s.transcripts, reused) }

func bump(counts *[2]atomic.Int64, replay bool) {
	if replay {
		counts[1].Add(1)
	} else {
		counts[0].Add(1)
	}
}

// Counters holds process-local adapter observations for metrics.
type Counters struct {
	Admitted, Replayed, Transcribed, Reused int64
}

// Counts snapshots the anonymous, process-local counters.
func (s *Sink) Counts() Counters {
	return Counters{
		Admitted: s.admissions[0].Load(), Replayed: s.admissions[1].Load(),
		Transcribed: s.transcripts[0].Load(), Reused: s.transcripts[1].Load(),
	}
}

// dbError keeps Postgres messages and details (which can contain row values) out of logs.
func dbError(operation string, err error) error {
	if fault, ok := errors.AsType[*pgconn.PgError](err); ok {
		return fmt.Errorf("%s: SQLSTATE %s", operation, fault.Code)
	}
	return fmt.Errorf("%s: %w", operation, err)
}
