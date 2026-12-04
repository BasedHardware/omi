package batchstore

import (
	"context"
	"fmt"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	eraseConversation = "conversation"
	eraseProtection   = "protection"
	eraseCancel       = "owner_cancel"
)

func checkIntakeFence(ctx context.Context, tx pgx.Tx, owner batch.Owner, generation int64, uploadID, conversation string, units []rules.AdmissionUnit) error {
	var floor int64
	if err := tx.QueryRow(ctx, "SELECT erased_generation FROM batch_owners WHERE uid=$1 AND engine_epoch=$2",
		owner.ID, owner.Epoch).Scan(&floor); err != nil {
		return fmt.Errorf("read batch generation floor: %w", err)
	}
	if generation < floor {
		return queue.ErrErased
	}
	subjects := make([]string, 0)
	for _, item := range units {
		subjects = append(subjects, conversationIDs(conversation, item.Unit)...)
	}
	slices.Sort(subjects)
	return checkSubjects(ctx, tx, owner, uploadID, slices.Compact(subjects))
}

func checkSubjects(ctx context.Context, tx pgx.Tx, owner batch.Owner, uploadID string, subjects []string) error {
	var blocked bool
	// A conversation tombstone also fences subsequent engine epochs for that owner.
	err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM batch_erase_fences f
        WHERE f.uid=$1 AND ((f.kind='owner_cancel' AND f.subject_hash=sha256(convert_to($2,'UTF8'))) OR
        (f.kind='conversation' AND f.subject_hash IN
            (SELECT sha256(convert_to(subject,'UTF8')) FROM unnest($3::text[]) AS subject))))`,
		owner.ID, uploadID, subjects).Scan(&blocked)
	if err != nil {
		return fmt.Errorf("check batch erase subjects: %w", err)
	}
	if blocked {
		return queue.ErrErased
	}
	return nil
}

func validateErase(tenant string, scope batch.EraseScope) error {
	if err := validOwner(tenant, scope.Owner); err != nil {
		return err
	}
	if scope.PrivacyGeneration < 0 {
		return ErrScope
	}
	switch scope.Kind {
	case eraseConversation:
		if scope.ConversationID != "" && scope.UploadID == "" {
			return nil
		}
	case eraseProtection:
		if scope.ConversationID == "" && scope.UploadID == "" && scope.PrivacyGeneration > 0 {
			return nil
		}
	case eraseCancel:
		if scope.UploadID != "" && scope.ConversationID == "" {
			return nil
		}
	}
	return ErrScope
}

// FenceErase records previously verified authority and stops future writes in scope.
// The caller supplies the independent Firestore erasure proof before invoking it.
func (s *Store) FenceErase(ctx context.Context, a queue.Admitting, scope batch.EraseScope) error {
	if err := a.Err(); err != nil {
		return err
	}
	if err := validateErase(a.Tenant(), scope); err != nil {
		return err
	}
	return s.ownerTx(ctx, scope.Owner, true, func(tx pgx.Tx) error {
		return fenceErase(ctx, tx, scope)
	})
}

func fenceErase(ctx context.Context, tx pgx.Tx, scope batch.EraseScope) error {
	if scope.Kind == eraseCancel {
		var active bool
		err := tx.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM queue_jobs q JOIN batch_units u
            ON q.uid=u.uid AND q.subject COLLATE "C"=u.unit_id
            WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.upload_id=$3 AND u.privacy_generation<=$4
                AND q.state='leased' AND q.lease_until > clock_timestamp())`,
			scope.Owner.ID, scope.Owner.Epoch, scope.UploadID, scope.PrivacyGeneration).Scan(&active)
		if err != nil {
			return err
		}
		if active {
			return queue.ErrDeferred
		}
	}
	if err := writeEraseFence(ctx, tx, scope); err != nil {
		return err
	}
	_, err := tx.Exec(ctx, eraseUnits+`
        UPDATE batch_units SET state=CASE WHEN log_sequence IS NULL THEN 'fenced' ELSE state END,
            grant_token=NULL,compute_grant=NULL
        WHERE uid=$1 AND engine_epoch=$2 AND unit_id IN (SELECT unit_id FROM scoped)`, eraseArgs(scope)...)
	return err
}

func writeEraseFence(ctx context.Context, tx pgx.Tx, scope batch.EraseScope) error {
	if scope.Kind == eraseProtection {
		_, err := tx.Exec(ctx, `UPDATE batch_owners SET erased_generation=greatest(erased_generation,$3)
            WHERE uid=$1 AND engine_epoch=$2`, scope.Owner.ID, scope.Owner.Epoch, scope.PrivacyGeneration)
		return err
	}
	subject := scope.ConversationID
	if scope.Kind == eraseCancel {
		subject = scope.UploadID
	}
	_, err := tx.Exec(ctx, `INSERT INTO batch_erase_fences(uid,engine_epoch,kind,subject_hash,privacy_generation)
        VALUES ($1,$2,$3,sha256(convert_to($4,'UTF8')),$5)
        ON CONFLICT (uid,engine_epoch,kind,subject_hash) DO UPDATE SET
            privacy_generation=greatest(batch_erase_fences.privacy_generation,excluded.privacy_generation)`,
		scope.Owner.ID, scope.Owner.Epoch, scope.Kind, subject, scope.PrivacyGeneration)
	return err
}

func requireEraseFence(ctx context.Context, tx pgx.Tx, scope batch.EraseScope) error {
	var fenced bool
	err := tx.QueryRow(ctx, `SELECT CASE WHEN $3='protection' THEN erased_generation >= $4 ELSE EXISTS (
            SELECT 1 FROM batch_erase_fences f WHERE f.uid=$1 AND f.engine_epoch=$2 AND f.kind=$3
                AND f.subject_hash=sha256(convert_to(CASE WHEN $3='conversation' THEN $5 ELSE $6 END,'UTF8'))
                AND f.privacy_generation >= $4)
        END FROM batch_owners WHERE uid=$1 AND engine_epoch=$2`, eraseArgs(scope)...).Scan(&fenced)
	if err != nil {
		return err
	}
	if !fenced {
		return ErrScope
	}
	return nil
}

const eraseUnits = `WITH scoped AS MATERIALIZED (
    SELECT unit_id,upload_id,log_sequence,previous_unit FROM batch_units
    WHERE uid=$1 AND engine_epoch=$2 AND CASE $3
        WHEN 'protection' THEN privacy_generation < $4
        WHEN 'conversation' THEN privacy_generation <= $4 AND conversation_ids @> ARRAY[$5::text COLLATE "C"]
        WHEN 'owner_cancel' THEN privacy_generation <= $4 AND upload_id=$6
        ELSE false END
)`

func eraseArgs(scope batch.EraseScope) []any {
	return []any{scope.Owner.ID, scope.Owner.Epoch, scope.Kind, scope.PrivacyGeneration, scope.ConversationID, scope.UploadID}
}

// EraseArtifacts lists undeleted immutable generations after the matching write fence.
func (s *Store) EraseArtifacts(ctx context.Context, a queue.Admitting, scope batch.EraseScope, limit int) ([]batch.Artifact, error) {
	if err := a.Err(); err != nil {
		return nil, err
	}
	if err := validateErase(a.Tenant(), scope); err != nil || limit <= 0 {
		return nil, ErrScope
	}
	var artifacts []batch.Artifact
	err := s.ownerTx(ctx, scope.Owner, true, func(tx pgx.Tx) error {
		if err := requireEraseFence(ctx, tx, scope); err != nil {
			return err
		}
		var err error
		artifacts, err = eraseArtifacts(ctx, tx, scope, limit)
		return err
	})
	return artifacts, err
}

func eraseArtifacts(ctx context.Context, tx pgx.Tx, scope batch.EraseScope, limit int) ([]batch.Artifact, error) {
	rows, err := tx.Query(ctx, eraseUnits+`
        SELECT `+artifactColumns+` FROM batch_artifacts a
        WHERE a.uid=$1 AND a.engine_epoch=$2 AND a.deleted_at IS NULL AND
            (a.unit_id IN (SELECT unit_id FROM scoped) OR a.kind='archive' AND EXISTS (
                SELECT 1 FROM batch_units u JOIN scoped s ON u.upload_id=s.upload_id
                WHERE u.uid=a.uid AND u.engine_epoch=a.engine_epoch AND u.unit_id=a.unit_id))
        ORDER BY a.unit_id,a.object_ref,a.generation,a.kind LIMIT $7`, append(eraseArgs(scope), min(limit, maxArtifactPage))...)
	if err != nil {
		return nil, fmt.Errorf("read scoped batch artifacts: %w", err)
	}
	return pgx.CollectRows(rows, scanArtifact)
}

// EraseBatchRows checkpoints one deletion page and removes the scoped units
// once all their artifact generations have been acknowledged.
func (s *Store) EraseBatchRows(ctx context.Context, a queue.Admitting, scope batch.EraseScope, deleted []batch.Artifact) error {
	if err := a.Err(); err != nil {
		return err
	}
	if err := validateErase(a.Tenant(), scope); err != nil || len(deleted) > maxArtifactPage {
		return ErrScope
	}
	return s.ownerTx(ctx, scope.Owner, true, func(tx pgx.Tx) error {
		return eraseBatchRows(ctx, tx, scope, deleted)
	})
}

func eraseBatchRows(ctx context.Context, tx pgx.Tx, scope batch.EraseScope, deleted []batch.Artifact) error {
	if err := requireEraseFence(ctx, tx, scope); err != nil {
		return err
	}
	for _, item := range deleted {
		if err := acknowledgeErase(ctx, tx, scope, item); err != nil {
			return err
		}
	}
	remaining, err := eraseArtifacts(ctx, tx, scope, 1)
	if err != nil || len(remaining) != 0 {
		return err
	}
	return deleteErasedUnits(ctx, tx, scope)
}

func acknowledgeErase(ctx context.Context, tx pgx.Tx, scope batch.EraseScope, item batch.Artifact) error {
	if ownerOf(item.Key) != scope.Owner {
		return ErrScope
	}
	var authorized bool
	err := tx.QueryRow(ctx, eraseUnits+`SELECT EXISTS (
        SELECT 1 FROM batch_units u WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.unit_id=$7
            AND (u.unit_id IN (SELECT unit_id FROM scoped) OR $8='archive'
                AND u.upload_id IN (SELECT upload_id FROM scoped)))`,
		append(eraseArgs(scope), item.Key.SegmentID, item.Kind)...).Scan(&authorized)
	if err != nil {
		return err
	}
	if authorized {
		return recordDeleted(ctx, tx, item, time.Time{})
	}
	// A retry after the row was erased need not acknowledge it again.
	return nil
}

func deleteErasedUnits(ctx context.Context, tx pgx.Tx, scope batch.EraseScope) error {
	// Leave only an ordering edge for committed units and remove empty upload records.
	// A partially erased upload can never replay its old immutable admission.
	_, err := tx.Exec(ctx, eraseUnits+`, edges AS (
        INSERT INTO batch_erased_log(uid,engine_epoch,log_sequence,unit_id,previous_unit)
        SELECT $1,$2,log_sequence,unit_id,previous_unit FROM scoped WHERE log_sequence IS NOT NULL
        ON CONFLICT DO NOTHING
    ), removed AS (
        DELETE FROM batch_units WHERE uid=$1 AND engine_epoch=$2 AND unit_id IN (SELECT unit_id FROM scoped)
    )
    UPDATE batch_uploads SET state='fenced'
    WHERE uid=$1 AND engine_epoch=$2 AND upload_id IN (SELECT upload_id FROM scoped)`, eraseArgs(scope)...)
	if err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `DELETE FROM batch_uploads i WHERE uid=$1 AND engine_epoch=$2 AND i.state='fenced'
        AND NOT EXISTS (SELECT 1 FROM batch_units u WHERE u.uid=i.uid AND u.engine_epoch=i.engine_epoch AND u.upload_id=i.upload_id)`,
		scope.Owner.ID, scope.Owner.Epoch)
	return err
}

// unitWriteFence evaluates locally established authority while the owner lock is held.
func unitWriteFence(ctx context.Context, tx pgx.Tx, key batch.UnitKey) error {
	var upload string
	var subjects []string
	var allowed bool
	err := tx.QueryRow(ctx, `SELECT u.upload_id,u.conversation_ids,u.privacy_generation>=o.erased_generation
        FROM batch_units u JOIN batch_owners o USING (uid,engine_epoch)
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.unit_id=$3`, key.OwnerID, key.Epoch, key.SegmentID).
		Scan(&upload, &subjects, &allowed)
	if err != nil {
		return absent(err)
	}
	if !allowed {
		return queue.ErrErased
	}
	return checkSubjects(ctx, tx, ownerOf(key), upload, subjects)
}
