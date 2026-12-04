package batchstore

import (
	"context"
	"fmt"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const maxArtifactPage = 256

const artifactColumns = `a.uid,a.engine_epoch,a.unit_id,a.object_ref,a.generation,a.kind,a.privacy_generation,a.cleanup_after`

func insertArtifact(ctx context.Context, tx pgx.Tx, key batch.UnitKey, generation int64, ref batch.ObjectRef, kind string) error {
	// A silence or no-speech receipt may carry no object.
	if ref == (batch.ObjectRef{}) && kind == "result" {
		return nil
	}
	if ref.URI == "" || ref.Generation <= 0 {
		return ErrScope
	}
	_, err := tx.Exec(ctx, `INSERT INTO batch_artifacts
        (uid,engine_epoch,unit_id,object_ref,generation,kind,privacy_generation)
        VALUES ($1,$2,$3,$4,$5,$6,$7) ON CONFLICT DO NOTHING`,
		key.OwnerID, key.Epoch, key.SegmentID, ref.URI, ref.Generation, kind, generation)
	return err
}

func scanArtifact(row pgx.CollectableRow) (batch.Artifact, error) {
	var item batch.Artifact
	var cleanup pgtype.Timestamptz
	err := row.Scan(&item.Key.OwnerID, &item.Key.Epoch, &item.Key.SegmentID, &item.Object.URI,
		&item.Object.Generation, &item.Kind, &item.PrivacyGeneration, &cleanup)
	item.CleanupAfter = cleanup.Time
	return item, err
}

// DueArtifacts returns a bounded page of cleanup-authorized object generations.
func (s *Store) DueArtifacts(ctx context.Context, g queue.Guarded, owner batch.Owner, limit int) ([]batch.Artifact, error) {
	if err := g.Err(); err != nil {
		return nil, err
	}
	if err := validOwner(g.Tenant(), owner); err != nil {
		return nil, err
	}
	if limit <= 0 {
		return nil, ErrScope
	}
	rows, err := s.pool.Query(ctx, `SELECT `+artifactColumns+` FROM batch_artifacts a
        WHERE a.uid=$1 AND a.engine_epoch=$2 AND a.deleted_at IS NULL AND a.cleanup_after <= statement_timestamp()
        ORDER BY a.cleanup_after,a.unit_id,a.object_ref,a.generation,a.kind LIMIT $3`,
		owner.ID, owner.Epoch, min(limit, maxArtifactPage))
	if err != nil {
		return nil, fmt.Errorf("read due batch artifacts: %w", err)
	}
	return pgx.CollectRows(rows, scanArtifact)
}

// RecordDeleted checkpoints exact object and privacy generations after retention deletes them.
func (s *Store) RecordDeleted(ctx context.Context, g queue.Guarded, artifacts []batch.Artifact) error {
	if err := g.Err(); err != nil {
		return err
	}
	if len(artifacts) == 0 {
		return nil
	}
	owner := ownerOf(artifacts[0].Key)
	if err := validOwner(g.Tenant(), owner); err != nil {
		return err
	}
	for _, item := range artifacts {
		if ownerOf(item.Key) != owner || item.CleanupAfter.IsZero() {
			return ErrScope
		}
	}
	return s.ownerTx(ctx, owner, true, func(tx pgx.Tx) error {
		for _, item := range artifacts {
			if err := recordDeleted(ctx, tx, item, item.CleanupAfter); err != nil {
				return err
			}
		}
		return nil
	})
}

func recordDeleted(ctx context.Context, tx pgx.Tx, item batch.Artifact, cleanup time.Time) error {
	var due any
	if !cleanup.IsZero() {
		due = cleanup
	}
	_, err := tx.Exec(ctx, `UPDATE batch_artifacts SET deleted_at=clock_timestamp()
        WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3 AND object_ref=$4 AND generation=$5 AND kind=$6
            AND privacy_generation=$7 AND deleted_at IS NULL
            AND ($8::timestamptz IS NULL OR (cleanup_after=$8 AND cleanup_after <= clock_timestamp()))`,
		item.Key.OwnerID, item.Key.Epoch, item.Key.SegmentID, item.Object.URI, item.Object.Generation,
		item.Kind, item.PrivacyGeneration, due)
	return err
}
