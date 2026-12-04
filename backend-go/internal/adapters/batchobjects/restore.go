package batchobjects

import (
	"context"
	"errors"
	"strconv"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var errRestoreSQL = errors.New("batch restore: postgres operation failed")

// OfflineRestore is the K5 schema adapter for an isolated restore with admission,
// workers and GPU writes stopped. Live workerd must use a queue-backed fence.
type OfflineRestore struct {
	Pool    *pgxpool.Pool
	Storage Store
}

var _ batch.EraseBackend = OfflineRestore{}

// Fence reapplies the admission floor or scoped fence in the offline database.
func (s OfflineRestore) Fence(ctx context.Context, a queue.Admitting, scope batch.EraseScope) (batch.EraseFence, error) {
	if err := validateAdmission(a, scope); err != nil {
		return batch.EraseFence{}, err
	}
	var err error
	switch scope.Kind {
	case batch.EraseAccount:
		// Queue account erasure closes admission when the object-first replay completes.
	case batch.EraseProtection:
		_, err = s.Pool.Exec(ctx, `UPDATE batch_owners
SET erased_generation=GREATEST(erased_generation,$2) WHERE uid=$1`, scope.Owner.ID, scope.PrivacyGeneration)
	case batch.EraseConversation, batch.EraseOwnerCancel:
		err = s.restoreSubjectFence(ctx, scope)
	}
	return batch.EraseFence{}, restoreError(ctx, err)
}

func (s OfflineRestore) restoreSubjectFence(ctx context.Context, scope batch.EraseScope) error {
	subject := scope.ConversationID
	if scope.Kind == batch.EraseOwnerCancel {
		subject = scope.UploadID
	}
	_, err := s.Pool.Exec(ctx, `INSERT INTO batch_erase_fences (uid,engine_epoch,kind,subject_hash,privacy_generation)
SELECT uid,engine_epoch,$2,sha256(convert_to($3,'UTF8')),$4
FROM batch_owners WHERE uid=$1 AND ($2='conversation' OR engine_epoch=$5)
ON CONFLICT (uid,engine_epoch,kind,subject_hash) DO UPDATE
SET privacy_generation=GREATEST(batch_erase_fences.privacy_generation,EXCLUDED.privacy_generation)`,
		scope.Owner.ID, scope.Kind, subject, scope.PrivacyGeneration, scope.Owner.Epoch)
	return err
}

const membersSQL = `WITH members AS (
 SELECT uid,engine_epoch,unit_id,upload_id,privacy_generation,log_sequence,previous_unit
 FROM batch_units
 WHERE uid=$1 AND (
  $2='account' OR
  ($2='protection' AND privacy_generation<$3) OR
  ($2='conversation' AND privacy_generation<=$3 AND conversation_ids @> ARRAY[$4::text]) OR
  ($2='owner_cancel' AND privacy_generation<=$3 AND upload_id=$5 AND engine_epoch=$6))
)`

func scopeArgs(scope batch.EraseScope) []any {
	return []any{scope.Owner.ID, scope.Kind, scope.PrivacyGeneration, scope.ConversationID, scope.UploadID, scope.Owner.Epoch}
}

const inventorySQL = membersSQL + `, inventory AS (
 SELECT jsonb_build_array('artifact',a.engine_epoch,a.unit_id,a.object_ref,a.generation,a.kind)::text AS cursor,
        a.engine_epoch,a.unit_id,a.object_ref,a.generation,a.privacy_generation,a.kind
 FROM batch_artifacts a JOIN batch_units u USING (uid,engine_epoch,unit_id)
 WHERE a.uid=$1 AND EXISTS (
  SELECT 1 FROM members m WHERE (m.uid,m.engine_epoch)=(u.uid,u.engine_epoch)
  AND (m.unit_id=u.unit_id OR (a.kind='archive' AND m.upload_id=u.upload_id)))
 UNION ALL
 SELECT 'owner-prefix',0,'','',0,0,'prefix' WHERE $2='account'
 UNION ALL
 SELECT DISTINCT jsonb_build_array('prefix',privacy_generation)::text,0,'','',0,privacy_generation,'prefix'
 FROM members WHERE $2='protection'
 UNION ALL
 SELECT DISTINCT jsonb_build_array('prefix',privacy_generation,engine_epoch,unit_id)::text,engine_epoch,unit_id,'',0,privacy_generation,'prefix'
 FROM members WHERE $2 IN ('conversation','owner_cancel')
)
SELECT cursor,engine_epoch,unit_id,object_ref,generation,privacy_generation,kind
FROM inventory WHERE cursor COLLATE "C" > $7 ORDER BY cursor COLLATE "C" LIMIT $8`

// Inventory reads pinned objects and deterministic orphan prefixes before row deletion.
func (s OfflineRestore) Inventory(ctx context.Context, a queue.Admitting, scope batch.EraseScope, after string, limit int) (batch.ErasePage, error) {
	if err := validateAdmission(a, scope); err != nil {
		return batch.ErasePage{}, err
	}
	rows, err := s.Pool.Query(ctx, inventorySQL, append(scopeArgs(scope), after, limit)...)
	if err != nil {
		return batch.ErasePage{}, restoreError(ctx, err)
	}
	defer rows.Close()
	var page batch.ErasePage
	for rows.Next() {
		item := batch.Artifact{Key: batch.UnitKey{OwnerID: scope.Owner.ID}}
		err := rows.Scan(&page.Next, &item.Key.Epoch, &item.Key.SegmentID, &item.Object.URI,
			&item.Object.Generation, &item.PrivacyGeneration, &item.Kind)
		if err != nil {
			return batch.ErasePage{}, restoreError(ctx, err)
		}
		if item.Kind == "prefix" {
			page.Prefixes = append(page.Prefixes, s.restorePrefix(scope, item))
			continue
		}
		page.Artifacts = append(page.Artifacts, item)
	}
	if len(page.Artifacts)+len(page.Prefixes) < limit {
		page.Next = ""
	}
	return page, restoreError(ctx, rows.Err())
}

func (s OfflineRestore) restorePrefix(scope batch.EraseScope, item batch.Artifact) string {
	uri := "gs://" + s.Storage.Bucket + "/" + s.Storage.ownerRoot(scope.Owner.ID) + "go/"
	if scope.Kind == batch.EraseAccount {
		return uri
	}
	uri += strconv.FormatInt(item.PrivacyGeneration, 10) + "/"
	if item.Key.SegmentID != "" {
		uri += strconv.FormatInt(item.Key.Epoch, 10) + "/" + hashID(item.Key.SegmentID) + "/"
	}
	return uri
}

const jobKeysSQL = membersSQL + `, keys AS (
 SELECT kind.prefix||octet_length(uid)||':'||uid||':'||engine_epoch||':'||unit_id AS key
 FROM members CROSS JOIN (VALUES ('bc:'),('bp:'),('bk:'),('bj:')) AS kind(prefix)
 UNION
 SELECT 'bu:'||octet_length(uid)||':'||uid||':'||engine_epoch||':'||upload_id FROM members
)
SELECT key FROM keys WHERE key COLLATE "C" > $7 ORDER BY key COLLATE "C" LIMIT $8`

// JobKeys returns existing and potential successor keys. The account cascade
// covers every queue kind and has its own permanent tenant tombstone.
func (s OfflineRestore) JobKeys(ctx context.Context, a queue.Admitting, scope batch.EraseScope, after string, limit int) ([]string, error) {
	if err := validateAdmission(a, scope); err != nil {
		return nil, err
	}
	if scope.Kind == batch.EraseAccount {
		return []string{}, nil
	}
	rows, err := s.Pool.Query(ctx, jobKeysSQL, append(scopeArgs(scope), after, limit)...)
	if err != nil {
		return nil, restoreError(ctx, err)
	}
	defer rows.Close()
	keys, err := pgx.CollectRows(rows, pgx.RowTo[string])
	return keys, restoreError(ctx, err)
}

const removeUnitsSQL = membersSQL + `, erased_edges AS (
 INSERT INTO batch_erased_log (uid,engine_epoch,log_sequence,unit_id,previous_unit)
 SELECT uid,engine_epoch,log_sequence,unit_id,COALESCE(previous_unit,'')
 FROM members WHERE log_sequence IS NOT NULL
 ON CONFLICT (uid,engine_epoch,log_sequence) DO NOTHING
), removed AS (
 DELETE FROM batch_units u USING members m
 WHERE (u.uid,u.engine_epoch,u.unit_id)=(m.uid,m.engine_epoch,m.unit_id)
), removed_archives AS (
 DELETE FROM batch_artifacts a USING batch_units u
 WHERE (a.uid,a.engine_epoch,a.unit_id)=(u.uid,u.engine_epoch,u.unit_id) AND a.kind='archive'
 AND EXISTS (SELECT 1 FROM members m WHERE (m.uid,m.engine_epoch,m.upload_id)=(u.uid,u.engine_epoch,u.upload_id))
 AND NOT EXISTS (SELECT 1 FROM members m WHERE (m.uid,m.engine_epoch,m.unit_id)=(u.uid,u.engine_epoch,u.unit_id))
)
UPDATE batch_uploads b SET state='fenced'
WHERE EXISTS (SELECT 1 FROM members m WHERE (m.uid,m.engine_epoch,m.upload_id)=(b.uid,b.engine_epoch,b.upload_id))`

// RemoveRows preserves ordering-only log edges. Account cleanup cascades from
// queue_tenants after the coordinator has removed all object versions.
func (s OfflineRestore) RemoveRows(ctx context.Context, a queue.Admitting, scope batch.EraseScope) error {
	if err := validateAdmission(a, scope); err != nil {
		return err
	}
	if scope.Kind == batch.EraseAccount {
		return nil
	}
	err := pg.InTx(ctx, s.Pool, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, removeUnitsSQL, scopeArgs(scope)...); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `DELETE FROM batch_uploads b
WHERE b.uid=$1 AND b.state='fenced' AND b.privacy_generation<=$2
 AND NOT EXISTS (SELECT 1 FROM batch_units u WHERE (u.uid,u.engine_epoch,u.upload_id)=(b.uid,b.engine_epoch,b.upload_id))`,
			scope.Owner.ID, scope.PrivacyGeneration)
		return err
	})
	return restoreError(ctx, err)
}

func validateAdmission(a queue.Admitting, scope batch.EraseScope) error {
	if err := a.Err(); err != nil {
		return err
	}
	if a.Tenant() != scope.Owner.ID {
		return batch.ErrEraseScope
	}
	return batch.ValidateEraseScope(scope)
}

func restoreError(ctx context.Context, err error) error {
	if err == nil {
		return nil
	}
	if ctx.Err() != nil {
		return ctx.Err()
	}
	return errRestoreSQL
}
