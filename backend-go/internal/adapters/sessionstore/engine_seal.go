package sessionstore

import (
	"context"
	"fmt"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Preserve the wire disposition while identifying the custody failure to the edge.
var (
	ErrEpochSealed     = fmt.Errorf("session epoch already sealed: %w", queue.ErrState)
	ErrReceiptConflict = fmt.Errorf("durable session receipt conflicts with manifest: %w", session.ErrInvalid)
)

// A purge waiting on a live conversation erases nothing and may wait for good,
// so it does not hold the epoch open. Any other unfinished purge does: it decides
// which receipts are cancelled, and it may wait on a legal hold.
const purgingOwner = `EXISTS (SELECT FROM session_privacy_purges WHERE uid=$1 AND finished_at IS NULL AND wait_reason IS DISTINCT FROM 'restore')`

// A retained, fully published recording keeps its Go summary obligation.
// The receipt transfer neither dispatches it nor marks it accepted.
const drainedSQL = `SELECT NOT (
			EXISTS (SELECT FROM session_chunks WHERE uid=$1 AND state IN ('pending','reserved')) OR
			EXISTS (SELECT FROM sessions s WHERE uid=$1 AND deleted_at IS NULL AND empty_at IS NULL
			    AND (revision<>flushed OR (summary_at IS NULL AND NOT (
			        kind='native_record' AND revision>0 AND conversation_id IS NOT NULL AND conversation_id=target_conversation_id
			        AND EXISTS (SELECT FROM session_record_retention r WHERE ` + recordingKey + ` AND r.blocked))))) OR
			` + purgingOwner + `)`

// SealEpoch rejects appends at or below epoch. The tenant row lock orders
// this seal with the transaction that acknowledges an upload. It reports
// whether all of the epoch's work has settled.
func (s *Store) SealEpoch(ctx context.Context, uid string, epoch int64) (bool, error) {
	return s.sealEpoch(ctx, uid, epoch, s.lockAdmission, drainedSQL)
}

// SealEpochEarly seals like SealEpoch but reports whether the receipts are
// final, not whether the epoch has drained. A seal freezes the committed
// receipts, so only an unfinished purge can still change them. Work already in
// the epoch carries on here: chunks and sessions do not depend on the seal.
//
// It also seals for an owner whose recording policy refuses Go. Nothing new is
// admitted for them. Work accepted before cloud sync went off still finishes;
// for any other refusal nothing is sent or published. An account being deleted
// stays refused.
func (s *Store) SealEpochEarly(ctx context.Context, uid string, epoch int64) (bool, error) {
	return s.sealEpoch(ctx, uid, epoch, s.lockSeal, "SELECT NOT "+purgingOwner)
}

func (s *Store) sealEpoch(ctx context.Context, uid string, epoch int64, lock func(context.Context, pgx.Tx, string) error, ready string) (bool, error) {
	var done bool
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := lock(ctx, tx, uid); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `INSERT INTO session_engine_seals (uid,sealed_through) VALUES ($1,$2)
			ON CONFLICT (uid) DO UPDATE SET sealed_through=GREATEST(session_engine_seals.sealed_through,EXCLUDED.sealed_through)`, uid, epoch); err != nil {
			return err
		}
		// Compute claims skip deleted sessions; settle any orphaned pending chunks
		// or expired unauthorized reservations left behind by an earlier tombstone
		// so they cannot block handback forever.
		if _, err := tx.Exec(ctx, `WITH orphaned AS (SELECT c.chunk_key FROM session_chunks c JOIN sessions s USING(uid,session_id)
				WHERE c.uid=$1 AND s.deleted_at IS NOT NULL
				  AND (c.state='pending' OR (c.state='reserved' AND c.authorized_at IS NULL AND c.lease_until<=statement_timestamp()))
				ORDER BY c.chunk_key FOR NO KEY UPDATE OF c)
			UPDATE session_chunks c SET state='failed',lease_until=NULL,settled_at=clock_timestamp()
			FROM orphaned WHERE c.uid=$1 AND c.chunk_key=orphaned.chunk_key`, uid); err != nil {
			return err
		}
		return tx.QueryRow(ctx, ready, uid).Scan(&done)
	})
	if err != nil {
		return false, err
	}
	return done, nil
}

// ExternalReceipt identifies an acknowledged Go upload in the Python ledger.
type ExternalReceipt struct {
	ContentID string `json:"content_id"`
	Handle    string `json:"handle"`
	Cancelled bool   `json:"cancelled"`
}

const sealReceiptPageSize = 100

func registerReceipt(ctx context.Context, tx pgx.Tx, uid, handle string, details session.UploadDetails) error {
	if !ValidKey(session.IdempotencyKey(details.ContentID)) || len(details.Keys) == 0 || details.EngineEpoch <= 0 {
		return session.ErrReceiptManifest
	}
	keys := make([]string, len(details.Keys))
	for i, key := range details.Keys {
		keys[i] = string(key)
	}
	if _, err := tx.Exec(ctx, `INSERT INTO session_external_receipts (uid,content_id,epoch,handle,keys)
		VALUES ($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING`, uid, details.ContentID, details.EngineEpoch, handle, keys); err != nil {
		return err
	}
	var bound bool
	err := tx.QueryRow(ctx, `SELECT epoch=$3 AND handle=$4 AND keys=$5 FROM session_external_receipts
		WHERE uid=$1 AND content_id=$2 AND epoch=$3`, uid, details.ContentID, details.EngineEpoch, handle, keys).Scan(&bound)
	if err == nil && !bound {
		return ErrReceiptConflict
	}
	return err
}

// SealedReceipts pages the committed manifests of an epoch that SealEpoch or
// SealEpochEarly reported ready.
func (s *Store) SealedReceipts(ctx context.Context, uid string, epoch int64, after string) ([]ExternalReceipt, error) {
	rows, err := s.pool.Query(ctx, `SELECT content_id,handle,cancelled FROM session_external_receipts
		WHERE uid=$1 AND epoch=$2 AND committed AND content_id>$3 ORDER BY content_id LIMIT $4`, uid, epoch, after, sealReceiptPageSize)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[ExternalReceipt])
}
