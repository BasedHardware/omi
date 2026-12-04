// Package batchstore persists the batch kernel's coordination facts on Postgres.
package batchstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Enqueuer is the queue's transaction-scoped insertion seam. It validates, deduplicates
// and applies queue funding policy to the entire slice using the supplied transaction.
type Enqueuer interface {
	EnqueueBatchTx(ctx context.Context, tx pgx.Tx, tenant string, jobs []queue.NewJob) error
}

// Store uses the same database and schema as the queue. The caller owns the pool.
type Store struct {
	pool  *pgxpool.Pool
	queue Enqueuer
}

// New binds a store to the queue's database. A nil enqueuer permits migration,
// reads and jobless transitions. Activation requiring a job then fails closed.
func New(pool *pgxpool.Pool, enqueuer Enqueuer) *Store {
	return &Store{pool: pool, queue: enqueuer}
}

var (
	// ErrScope means the requested owner, epoch, or unit did not match the capability.
	ErrScope = errors.New("batchstore: scope mismatch")
	// ErrConflict means the first durable input or receipt differs from the retry.
	ErrConflict = errors.New("batchstore: immutable record conflict")
	// ErrQueueWiring means activation requires the queue's transaction-scoped enqueuer.
	ErrQueueWiring = errors.New("batchstore: transaction-scoped queue enqueuer required")
)

func validOwner(tenant string, owner batch.Owner) error {
	if owner.ID == "" || owner.ID != tenant || owner.Epoch <= 0 {
		return ErrScope
	}
	return nil
}

func ownerOf(key batch.UnitKey) batch.Owner {
	return batch.Owner{ID: key.OwnerID, Epoch: key.Epoch}
}

// lockTenant takes the queue erasure barrier on the writing transaction itself.
// Non-blocking acquisition avoids waiting behind an eraser that already waits on the
// caller's queue capability. After the lock, use a fresh snapshot to check the tombstone.
func lockTenant(ctx context.Context, tx pgx.Tx, uid string) error {
	var locked bool
	if err := tx.QueryRow(ctx, "SELECT pg_try_advisory_xact_lock_shared(hashtextextended($1,447119))", uid).Scan(&locked); err != nil {
		return fmt.Errorf("lock batch tenant: %w", err)
	}
	if !locked {
		return queue.ErrDeferred
	}
	var erased bool
	err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM queue_erasure
        WHERE tenant_hash=(SELECT sha256(erasure_salt || convert_to($1,'UTF8')) FROM queue_settings))`, uid).Scan(&erased)
	if err != nil {
		return fmt.Errorf("check batch tenant erasure: %w", err)
	}
	if erased {
		return queue.ErrErased
	}
	return nil
}

func (s *Store) ownerTx(ctx context.Context, owner batch.Owner, allowHistorical bool, fn func(pgx.Tx) error) error {
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := lockTenant(ctx, tx, owner.ID); err != nil {
			return err
		}
		var epoch int64
		err := tx.QueryRow(ctx, `SELECT engine_epoch FROM batch_owners
            WHERE uid=$1 AND engine_epoch=$2 FOR UPDATE`, owner.ID, owner.Epoch).Scan(&epoch)
		if err != nil {
			return fmt.Errorf("lock batch owner: %w", absent(err))
		}
		if !allowHistorical {
			if err := tx.QueryRow(ctx, "SELECT max(engine_epoch) FROM batch_owners WHERE uid=$1", owner.ID).Scan(&epoch); err != nil {
				return fmt.Errorf("read current batch epoch: %w", err)
			}
			if epoch != owner.Epoch {
				return ErrScope
			}
		}
		return fn(tx)
	})
}

func absent(err error) error {
	if errors.Is(err, pgx.ErrNoRows) {
		return queue.ErrAbsent
	}
	return err
}

func validPosition(p rules.Position) bool {
	return p.SegmentID != "" && !math.IsNaN(p.CaptureAt) && !math.IsInf(p.CaptureAt, 0)
}

func watermark(p *rules.Position) (capture *float64, unit *string) {
	if p == nil {
		return nil, nil
	}
	return &p.CaptureAt, &p.SegmentID
}

// SeedOwner installs the immutable starting head for one owner epoch.
func (s *Store) SeedOwner(ctx context.Context, a queue.Admitting, owner batch.Owner, head rules.Head) error {
	if err := a.Err(); err != nil {
		return err
	}
	if err := validOwner(a.Tenant(), owner); err != nil {
		return err
	}
	if head.Sequence < 0 || head.ProjectedSequence < 0 || head.ProjectedSequence > head.Sequence ||
		(head.Watermark != nil && !validPosition(*head.Watermark)) {
		return ErrScope
	}
	return pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		return seedOwner(ctx, tx, owner, head)
	})
}

func seedOwner(ctx context.Context, tx pgx.Tx, owner batch.Owner, head rules.Head) error {
	if err := lockTenant(ctx, tx, owner.ID); err != nil {
		return err
	}
	// Serialize concurrent first seeds without acquiring a queue row lock before the owner.
	if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,447125))", owner.ID); err != nil {
		return fmt.Errorf("lock seed tenant: %w", err)
	}
	if _, err := tx.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", owner.ID); err != nil {
		return fmt.Errorf("ensure queue tenant: %w", err)
	}
	var latest int64
	var floor int64
	err := tx.QueryRow(ctx, `SELECT engine_epoch,erased_generation FROM batch_owners
        WHERE uid=$1 ORDER BY engine_epoch DESC LIMIT 1 FOR UPDATE`, owner.ID).Scan(&latest, &floor)
	if err != nil && !errors.Is(err, pgx.ErrNoRows) {
		return fmt.Errorf("lock previous batch seed: %w", err)
	}
	at, id := watermark(head.Watermark)
	tag, err := tx.Exec(ctx, `INSERT INTO batch_owners
        (uid,engine_epoch,log_sequence,log_tail,watermark_at_s,watermark_unit,projected_sequence,seed,erased_generation)
        SELECT $1,$2,$3,$4,$5,$6,$7,$8,$9 WHERE $2::bigint >= $10::bigint
        ON CONFLICT (uid,engine_epoch) DO NOTHING`, owner.ID, owner.Epoch, head.Sequence,
		head.Tail, at, id, head.ProjectedSequence, head, floor, latest)
	if err != nil {
		return fmt.Errorf("write batch seed: %w", err)
	}
	if tag.RowsAffected() == 1 {
		return nil
	}
	var same bool
	if err := tx.QueryRow(ctx, `SELECT seed=$3::jsonb FROM batch_owners
        WHERE uid=$1 AND engine_epoch=$2`, owner.ID, owner.Epoch, head).Scan(&same); err != nil {
		return fmt.Errorf("read batch seed: %w", absent(err))
	}
	if !same {
		return ErrConflict
	}
	return nil
}

func databaseNow(ctx context.Context, db interface {
	QueryRow(context.Context, string, ...any) pgx.Row
}) (time.Time, error) {
	var now time.Time
	err := db.QueryRow(ctx, "SELECT clock_timestamp()").Scan(&now)
	return now, err
}

// WorkerNow returns the database clock while the worker capability is live.
func (s *Store) WorkerNow(ctx context.Context, g queue.Guarded) (time.Time, error) {
	if err := g.Err(); err != nil {
		return time.Time{}, err
	}
	return databaseNow(ctx, s.pool)
}

// AdmissionNow returns the database clock while the admission capability is live.
func (s *Store) AdmissionNow(ctx context.Context, a queue.Admitting) (time.Time, error) {
	if err := a.Err(); err != nil {
		return time.Time{}, err
	}
	return databaseNow(ctx, s.pool)
}

// sameReceipt compares value data, including optional evidence, across decoded retries.
func sameReceipt(left, right batch.ResultReceipt) bool {
	a, aErr := canonicalJSON(left.LanguageReceipt)
	b, bErr := canonicalJSON(right.LanguageReceipt)
	left.LanguageReceipt, right.LanguageReceipt = a, b
	encodedLeft, leftErr := json.Marshal(left)
	encodedRight, rightErr := json.Marshal(right)
	return aErr == nil && bErr == nil && leftErr == nil && rightErr == nil && bytes.Equal(encodedLeft, encodedRight)
}

func canonicalJSON(raw []byte) ([]byte, error) {
	var value any
	if len(raw) != 0 {
		if err := json.Unmarshal(raw, &value); err != nil {
			return nil, err
		}
	}
	return json.Marshal(value)
}

var (
	_ batch.Intake        = (*Store)(nil)
	_ batch.ComputeStore  = (*Store)(nil)
	_ batch.PaidLedger    = (*Store)(nil)
	_ batch.ArtifactStore = (*Store)(nil)
	_ batch.Erasure       = (*Store)(nil)
	_ batch.Clock         = (*Store)(nil)
)
