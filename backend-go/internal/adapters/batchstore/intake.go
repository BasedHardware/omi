package batchstore

import (
	"context"
	"errors"
	"fmt"
	"slices"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// Prepare persists the complete inert sibling set. The receipt supplies the content ID at activation.
func (s *Store) Prepare(ctx context.Context, a queue.Admitting, decision rules.AdmissionDecision) (rules.AdmissionDecision, error) {
	return s.PrepareUpload(ctx, a, batch.Upload{}, decision, queue.NewJob{})
}

// PrepareUpload reserves the content key and inventories the archive before the
// remote receipt exists. It inserts the recovery obligation in the same transaction.
func (s *Store) PrepareUpload(ctx context.Context, a queue.Admitting, upload batch.Upload, decision rules.AdmissionDecision, recovery queue.NewJob) (rules.AdmissionDecision, error) {
	if err := a.Err(); err != nil {
		return rules.AdmissionDecision{}, err
	}
	if err := validatePreparation(a.Tenant(), upload, decision); err != nil {
		return rules.AdmissionDecision{}, err
	}
	first := decision.Units[0].Unit
	owner := ownerOf(first.Key)
	var stored rules.AdmissionDecision
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var err error
		stored, err = prepare(ctx, tx, owner, upload, decision)
		if err != nil {
			return err
		}
		if recovery.Key == "" || stored.Disposition != rules.Accepted || stored.UploadID != recovery.Subject {
			return nil
		}
		if s.queue == nil {
			return ErrQueueWiring
		}
		if recovery.Tenant != owner.ID || recovery.Kind != "batch_admission_recovery" ||
			recovery.Key != fmt.Sprintf("ba:%d:%s:%d:%s", len(owner.ID), owner.ID, owner.Epoch, stored.UploadID) {
			return ErrScope
		}
		return s.queue.EnqueueBatchTx(ctx, tx, owner.ID, []queue.NewJob{recovery})
	})
	return stored, err
}

func validatePreparation(tenant string, upload batch.Upload, decision rules.AdmissionDecision) error {
	if (decision.Disposition != rules.Accepted && decision.Disposition != rules.CacheHit) || decision.Digest == "" ||
		decision.UploadID == "" || len(decision.Units) < 1 || len(decision.Units) > 128 {
		return ErrScope
	}
	first := decision.Units[0].Unit
	owner := ownerOf(first.Key)
	if err := validOwner(tenant, owner); err != nil {
		return err
	}
	if upload.ContentID != "" && (upload.OwnerID != owner.ID || upload.Epoch != owner.Epoch ||
		upload.UploadID != decision.UploadID || upload.PrivacyGeneration != first.PrivacyGeneration) {
		return ErrScope
	}
	for ordinal, item := range decision.Units {
		u := item.Unit
		if ownerOf(u.Key) != owner || u.Key.SegmentID != u.Position.SegmentID || !validPosition(u.Position) ||
			u.UploadID != decision.UploadID || u.Ordinal != ordinal || u.PrivacyGeneration != first.PrivacyGeneration {
			return ErrScope
		}
		switch item.State {
		case rules.Pending, rules.Held:
			if item.Result != nil {
				return ErrScope
			}
		case rules.ResultReady:
			if item.Result == nil {
				return ErrScope
			}
		case rules.Binding, rules.Committed, rules.Dead, rules.ExpiredUnfunded, rules.Fenced:
			return ErrScope
		}
	}
	return nil
}

func prepare(ctx context.Context, tx pgx.Tx, owner batch.Owner, upload batch.Upload, decision rules.AdmissionDecision) (rules.AdmissionDecision, error) {
	generation := decision.Units[0].Unit.PrivacyGeneration
	var uploadID, digest, state string
	err := tx.QueryRow(ctx, `SELECT upload_id,envelope_digest,state FROM batch_uploads
        WHERE uid=$1 AND engine_epoch=$2 AND (upload_id=$3 OR content_id=NULLIF($4,''))
        ORDER BY upload_id LIMIT 1`, owner.ID, owner.Epoch, decision.UploadID, upload.ContentID).Scan(&uploadID, &digest, &state)
	if err != nil && !errors.Is(err, pgx.ErrNoRows) {
		return rules.AdmissionDecision{}, fmt.Errorf("read batch intake: %w", err)
	}
	if err == nil {
		return replayPreparation(ctx, tx, owner, upload.ConversationID, generation, uploadID, state, digest == decision.Digest)
	}
	if decision.Disposition == rules.CacheHit {
		return rules.AdmissionDecision{}, queue.ErrAbsent
	}
	if err := checkIntakeFence(ctx, tx, owner, generation, decision.UploadID, upload.ConversationID, decision.Units); err != nil {
		return rules.AdmissionDecision{}, err
	}
	projectionEnvelope := upload
	projectionEnvelope.Units, projectionEnvelope.Archive = nil, nil
	if _, err := tx.Exec(ctx, `INSERT INTO batch_uploads
        (uid,engine_epoch,upload_id,content_id,envelope_digest,privacy_generation,unit_count,state,projection_envelope)
        VALUES ($1,$2,$3,NULLIF($4,''),$5,$6,$7,'binding',$8)`,
		owner.ID, owner.Epoch, decision.UploadID, upload.ContentID, decision.Digest, generation, len(decision.Units), projectionEnvelope); err != nil {
		return rules.AdmissionDecision{}, fmt.Errorf("write batch intake: %w", err)
	}
	for _, item := range decision.Units {
		if err := insertUnit(ctx, tx, item, upload.ConversationID); err != nil {
			return rules.AdmissionDecision{}, err
		}
	}
	first := decision.Units[0].Unit
	for _, ref := range upload.Archive {
		if err := insertArtifact(ctx, tx, first.Key, generation, ref, "archive"); err != nil {
			return rules.AdmissionDecision{}, err
		}
	}
	return decision, nil
}

func replayPreparation(ctx context.Context, tx pgx.Tx, owner batch.Owner, conversation string, generation int64,
	uploadID, state string, sameDigest bool) (rules.AdmissionDecision, error) {
	if !sameDigest {
		return rules.AdmissionDecision{Disposition: rules.Busy, UploadID: uploadID}, nil
	}
	stored, err := readPrepared(ctx, tx, owner, uploadID)
	if err != nil {
		return rules.AdmissionDecision{}, err
	}
	if err := checkIntakeFence(ctx, tx, owner, generation, uploadID, conversation, stored.Units); err != nil {
		return rules.AdmissionDecision{}, err
	}
	if state == "admitted" {
		stored.Disposition = rules.CacheHit
	}
	return stored, nil
}

func conversationIDs(conversation string, u batch.Unit) []string {
	subjects := slices.Concat([]string{conversation, u.TargetConversationID, u.CaptureSourceID}, u.SourceConversationIDs)
	subjects = slices.DeleteFunc(subjects, func(id string) bool { return id == "" })
	slices.Sort(subjects)
	return slices.Compact(subjects)
}

func insertUnit(ctx context.Context, tx pgx.Tx, item rules.AdmissionUnit, conversation string) error {
	u := item.Unit
	var initial any
	if item.Result != nil {
		initial = *item.Result
	}
	if _, err := tx.Exec(ctx, `INSERT INTO batch_units
        (uid,engine_epoch,unit_id,upload_id,ordinal,capture_at_s,privacy_generation,conversation_ids,
         envelope,initial_state,initial_result,reason,state)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,'binding')`, u.Key.OwnerID, u.Key.Epoch,
		u.Key.SegmentID, u.UploadID, u.Ordinal, u.Position.CaptureAt, u.PrivacyGeneration,
		conversationIDs(conversation, u), u, item.State, initial, item.Reason); err != nil {
		return fmt.Errorf("write batch unit: %w", err)
	}
	if err := insertArtifact(ctx, tx, u.Key, u.PrivacyGeneration, u.Audio, "input"); err != nil {
		return err
	}
	if item.Result != nil {
		return insertArtifact(ctx, tx, u.Key, u.PrivacyGeneration, item.Result.Object, "result")
	}
	return nil
}

func readPrepared(ctx context.Context, tx pgx.Tx, owner batch.Owner, uploadID string) (rules.AdmissionDecision, error) {
	decision := rules.AdmissionDecision{Disposition: rules.Accepted, UploadID: uploadID}
	var state string
	var count int
	err := tx.QueryRow(ctx, `SELECT envelope_digest,state,unit_count FROM batch_uploads
        WHERE uid=$1 AND engine_epoch=$2 AND upload_id=$3`, owner.ID, owner.Epoch, uploadID).Scan(&decision.Digest, &state, &count)
	if err != nil {
		return rules.AdmissionDecision{}, fmt.Errorf("read prepared batch upload: %w", absent(err))
	}
	if state == "fenced" {
		return rules.AdmissionDecision{}, queue.ErrErased
	}
	rows, err := tx.Query(ctx, `SELECT envelope,initial_state,reason,initial_result,capture_at_s FROM batch_units
        WHERE uid=$1 AND engine_epoch=$2 AND upload_id=$3 ORDER BY ordinal`, owner.ID, owner.Epoch, uploadID)
	if err != nil {
		return rules.AdmissionDecision{}, fmt.Errorf("read prepared batch units: %w", err)
	}
	var item rules.AdmissionUnit
	var capture float64
	_, err = pgx.ForEachRow(rows, []any{&item.Unit, &item.State, &item.Reason, &item.Result, &capture}, func() error {
		item.Unit.Position.CaptureAt = capture
		decision.Units = append(decision.Units, item)
		item = rules.AdmissionUnit{}
		return nil
	})
	if err != nil {
		return rules.AdmissionDecision{}, fmt.Errorf("scan prepared batch units: %w", err)
	}
	if len(decision.Units) != count {
		return rules.AdmissionDecision{}, queue.ErrErased
	}
	return decision, nil
}

// Prepared loads the unit proposals that were durably bound before ledger admission.
func (s *Store) Prepared(ctx context.Context, g queue.Guarded, owner batch.Owner, uploadID string) (rules.AdmissionDecision, error) {
	if err := g.Err(); err != nil {
		return rules.AdmissionDecision{}, err
	}
	if err := validOwner(g.Tenant(), owner); err != nil {
		return rules.AdmissionDecision{}, err
	}
	var decision rules.AdmissionDecision
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var err error
		decision, err = readPrepared(ctx, tx, owner, uploadID)
		return err
	})
	return decision, err
}

// CancelPreparation removes an inert upload after a definitive remote refusal.
func (s *Store) CancelPreparation(ctx context.Context, g queue.Guarded, owner batch.Owner, uploadID string) error {
	if err := g.Err(); err != nil {
		return err
	}
	if err := validOwner(g.Tenant(), owner); err != nil {
		return err
	}
	return s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		// Keep the inventory until cleanup. Mark it due before removing runnable state.
		_, err := tx.Exec(ctx, `WITH cancelled AS (
            UPDATE batch_uploads SET state='fenced' WHERE uid=$1 AND engine_epoch=$2 AND upload_id=$3
                AND state='binding' RETURNING upload_id
        ), units AS (
            UPDATE batch_units SET state='fenced' WHERE uid=$1 AND engine_epoch=$2 AND upload_id IN (SELECT upload_id FROM cancelled)
                RETURNING unit_id
        )
        UPDATE batch_artifacts SET cleanup_after=clock_timestamp()
        WHERE uid=$1 AND engine_epoch=$2 AND unit_id IN (SELECT unit_id FROM units)`, owner.ID, owner.Epoch, uploadID)
		return err
	})
}

// PreparedAuthority returns the durable content key and exact conversation
// scope that the recovery worker must verify against the remote ledger.
func (s *Store) PreparedAuthority(ctx context.Context, g queue.Guarded, owner batch.Owner, uploadID string) (batch.Authority, error) {
	if err := g.Err(); err != nil {
		return batch.Authority{}, err
	}
	if err := validOwner(g.Tenant(), owner); err != nil {
		return batch.Authority{}, err
	}
	authority := batch.Authority{Owner: owner, UploadID: uploadID}
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		err := tx.QueryRow(ctx, `SELECT content_id,privacy_generation FROM batch_uploads
            WHERE uid=$1 AND engine_epoch=$2 AND upload_id=$3 AND content_id IS NOT NULL AND state<>'fenced'`,
			owner.ID, owner.Epoch, uploadID).Scan(&authority.ContentID, &authority.PrivacyGeneration)
		if err != nil {
			return absent(err)
		}
		authority.ConversationIDs, err = preparedSubjects(ctx, tx, owner, uploadID)
		return err
	})
	return authority, err
}

// preparedSubjects is the union of the frozen upload and sibling identities.
func preparedSubjects(ctx context.Context, tx pgx.Tx, owner batch.Owner, uploadID string) ([]string, error) {
	var subjects []string
	err := tx.QueryRow(ctx, `SELECT ARRAY(
        SELECT DISTINCT subject COLLATE "C" FROM batch_units u,unnest(u.conversation_ids) subject
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.upload_id=$3 ORDER BY subject COLLATE "C"
    )`, owner.ID, owner.Epoch, uploadID).Scan(&subjects)
	return subjects, err
}
