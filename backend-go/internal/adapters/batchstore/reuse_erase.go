package batchstore

import (
	"context"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// ReuseArtifacts inventories accepted raw packs that have not been transferred
// to ordinary retention and exact pre-unit alias stages. Account erasure runs
// this under its object-first callback before the queue tenant cascade.
func (s *Store) ReuseArtifacts(ctx context.Context, a queue.Admitting, scope batch.EraseScope, limit int) ([]batch.Artifact, error) {
	if limit < 1 {
		return nil, ErrScope
	}
	page, err := s.reuseErasePage(ctx, a, scope, "", min(limit, maxArtifactPage))
	return page.Artifacts, err
}

const reuseEraseCTE = `WITH groups AS (
    SELECT DISTINCT m.uid,m.engine_epoch,m.group_id
    FROM batchreuse_coalesce_members m JOIN batchreuse_coalesce_groups g USING(uid,engine_epoch,group_id)
    WHERE m.uid=$1 AND ($3='account' OR m.engine_epoch=$2) AND CASE $3
        WHEN 'account' THEN true
        WHEN 'protection' THEN g.privacy_generation < $4
        WHEN 'conversation' THEN g.privacy_generation <= $4 AND $5=ANY(m.subjects)
        WHEN 'owner_cancel' THEN g.privacy_generation <= $4 AND (m.upload_id=$6 OR m.target_upload_id=$6)
        ELSE false END
), reuse_objects AS (
    SELECT m.uid,m.engine_epoch,m.source_id AS unit_id,m.pack_uri AS object_ref,m.pack_generation AS generation,
        'archive' AS kind,g.privacy_generation
    FROM batchreuse_coalesce_members m JOIN groups x USING(uid,engine_epoch,group_id)
    JOIN batchreuse_coalesce_groups g USING(uid,engine_epoch,group_id)
    WHERE m.target_upload_id IS NULL
    UNION ALL
    SELECT r.uid,r.engine_epoch,r.unit_id,r.object_ref,r.generation,r.kind,r.privacy_generation
    FROM batchreuse_source_stages r
    WHERE r.uid=$1 AND ($3='account' OR r.engine_epoch=$2) AND CASE $3
        WHEN 'account' THEN true
        WHEN 'protection' THEN r.privacy_generation < $4
        WHEN 'conversation' THEN r.privacy_generation <= $4 AND $5=ANY(r.dependencies)
        WHEN 'owner_cancel' THEN r.privacy_generation <= $4 AND r.upload_id=$6
        ELSE false END
)`

// RemoveReuseRows removes scoped reuse metadata after object deletion. The
// ordinary erasure transaction removes admitted units and cascades alias rows.
func (s *Store) RemoveReuseRows(ctx context.Context, a queue.Admitting, scope batch.EraseScope) error {
	if err := liveAdmission(a, scope.Owner); err != nil {
		return err
	}
	if batch.ValidateEraseScope(scope) != nil {
		return ErrScope
	}
	return s.ownerTx(ctx, scope.Owner, true, func(tx pgx.Tx) error {
		if err := requireEraseFence(ctx, tx, scope); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, reuseEraseCTE+`, removed_groups AS (
            DELETE FROM batchreuse_coalesce_groups g USING groups x
            WHERE g.uid=x.uid AND g.engine_epoch=x.engine_epoch AND g.group_id=x.group_id
        ), removed_stages AS (
            DELETE FROM batchreuse_source_stages r USING reuse_objects o
            WHERE r.uid=o.uid AND r.engine_epoch=o.engine_epoch AND r.unit_id=o.unit_id
                AND r.kind=o.kind AND r.object_ref=o.object_ref AND r.generation=o.generation
        )
        DELETE FROM batchreuse_source_primaries p WHERE p.uid=$1 AND p.engine_epoch=$2 AND (
            $3='conversation' AND p.privacy_generation <= $4 AND $5=ANY(p.dependencies)
            OR $3='protection' AND p.privacy_generation < $4
            OR $3='owner_cancel' AND p.privacy_generation <= $4 AND EXISTS (
                SELECT 1 FROM batch_units u WHERE u.uid=p.uid AND u.engine_epoch=p.engine_epoch
                    AND u.unit_id=p.unit_id AND u.upload_id=$6))`, eraseArgs(scope)...)
		return err
	})
}

// WithReuseErasure extends the object-first coordinator's inventory with
// pre-unit custody. Staged objects are paged before ordinary rows are removed.
func (s *Store) WithReuseErasure(base batch.EraseBackend) batch.EraseBackend {
	return reuseErasure{EraseBackend: base, store: s}
}

type reuseErasure struct {
	batch.EraseBackend
	store *Store
}

func (r reuseErasure) Inventory(ctx context.Context, a queue.Admitting, scope batch.EraseScope, after string, limit int) (batch.ErasePage, error) {
	if after == "" || after[0] == '0' {
		var cursor string
		if after != "" {
			cursor = after[1:]
		}
		page, err := r.EraseBackend.Inventory(ctx, a, scope, cursor, limit)
		if page.Next == "" {
			page.Next = "1"
		} else {
			page.Next = "0" + page.Next
		}
		return page, err
	}
	if after[0] != '1' || limit < 1 {
		return batch.ErasePage{}, ErrScope
	}
	return r.store.reuseErasePage(ctx, a, scope, after[1:], min(limit, maxArtifactPage))
}

func (r reuseErasure) RemoveRows(ctx context.Context, a queue.Admitting, scope batch.EraseScope) error {
	if scope.Kind != batch.EraseAccount {
		if err := r.store.RemoveReuseRows(ctx, a, scope); err != nil {
			return err
		}
	}
	return r.EraseBackend.RemoveRows(ctx, a, scope)
}

func (s *Store) reuseErasePage(ctx context.Context, a queue.Admitting, scope batch.EraseScope, after string, limit int) (batch.ErasePage, error) {
	if err := a.Err(); err != nil {
		return batch.ErasePage{}, err
	}
	if a.Tenant() != scope.Owner.ID || batch.ValidateEraseScope(scope) != nil {
		return batch.ErasePage{}, ErrScope
	}
	rows, err := s.pool.Query(ctx, reuseEraseCTE+`, ordered AS (
        SELECT uid,engine_epoch,unit_id,object_ref,generation,kind,privacy_generation,
          encode(sha256(convert_to(jsonb_build_array(engine_epoch,unit_id,object_ref,generation,kind)::text,'UTF8')),'hex') COLLATE "C" AS cursor
        FROM reuse_objects
    ) SELECT uid,engine_epoch,unit_id,object_ref,generation,kind,privacy_generation,cursor FROM ordered
      WHERE cursor > $8 ORDER BY cursor LIMIT $7`, append(eraseArgs(scope), limit, after)...)
	if err != nil {
		return batch.ErasePage{}, err
	}
	var page batch.ErasePage
	var item batch.Artifact
	var cursor string
	_, err = pgx.ForEachRow(rows, []any{&item.Key.OwnerID, &item.Key.Epoch, &item.Key.SegmentID, &item.Object.URI,
		&item.Object.Generation, &item.Kind, &item.PrivacyGeneration, &cursor}, func() error {
		page.Artifacts = append(page.Artifacts, item)
		return nil
	})
	if len(page.Artifacts) == limit {
		page.Next = "1" + cursor
	}
	return page, err
}
