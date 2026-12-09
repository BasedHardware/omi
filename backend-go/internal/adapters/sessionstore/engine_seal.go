package sessionstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// SealEpoch rejects appends at or below epoch. The tenant row lock orders
// this seal with the transaction that acknowledges an upload.
func (s *Store) SealEpoch(ctx context.Context, uid string, epoch int64) (bool, error) {
	var drained bool
	err := pg.InTx(ctx, s.pool, func(tx pgx.Tx) error {
		if err := s.lockAdmission(ctx, tx, uid); err != nil {
			return err
		}
		if _, err := tx.Exec(ctx, `INSERT INTO session_engine_seals (uid,sealed_through) VALUES ($1,$2)
			ON CONFLICT (uid) DO UPDATE SET sealed_through=GREATEST(session_engine_seals.sealed_through,EXCLUDED.sealed_through)`, uid, epoch); err != nil {
			return err
		}
		return tx.QueryRow(ctx, `SELECT NOT (
			EXISTS (SELECT FROM session_chunks WHERE uid=$1 AND state IN ('pending','reserved')) OR
			EXISTS (SELECT FROM sessions WHERE uid=$1 AND deleted_at IS NULL AND empty_at IS NULL
			    AND (revision<>flushed OR summary_at IS NULL)) OR
			EXISTS (SELECT FROM session_external_receipts r CROSS JOIN LATERAL unnest(r.keys) k(chunk)
			    WHERE r.uid=$1 AND r.epoch=$2 AND NOT r.cancelled AND NOT EXISTS (
			        SELECT FROM session_chunks c WHERE c.uid=r.uid AND c.chunk_key=k.chunk
			            AND c.upload_ids @> ARRAY[r.handle])))`, uid, epoch).Scan(&drained)
	})
	if err != nil {
		return false, err
	}
	return drained, nil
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
		return session.ErrInvalid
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
		WHERE uid=$1 AND content_id=$2`, uid, details.ContentID, details.EngineEpoch, handle, keys).Scan(&bound)
	if err == nil && !bound {
		return session.ErrInvalid
	}
	return err
}

// SealedReceipts pages full manifests after all acknowledged work has settled.
// A partly committed multipart upload needs reconciliation before handback.
func (s *Store) SealedReceipts(ctx context.Context, uid string, epoch int64, after string) ([]ExternalReceipt, error) {
	rows, err := s.pool.Query(ctx, `SELECT content_id,handle,cancelled FROM session_external_receipts
		WHERE uid=$1 AND epoch=$2 AND content_id>$3 ORDER BY content_id LIMIT $4`, uid, epoch, after, sealReceiptPageSize)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, pgx.RowToStructByPos[ExternalReceipt])
}
