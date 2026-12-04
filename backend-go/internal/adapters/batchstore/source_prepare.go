package batchstore

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var _ batch.SourcePreparer = (*Store)(nil)

// PrepareSourceUpload confirms every proposal before evaluating any ordinary
// sibling. A failure rolls back the whole upload, including the recovery job.
func (s *Store) PrepareSourceUpload(ctx context.Context, a queue.Admitting, req batch.SourcePreparation) (rules.AdmissionDecision, error) {
	u := req.Facts.Upload
	owner := batch.Owner{ID: u.OwnerID, Epoch: u.Epoch}
	if err := liveAdmission(a, owner); err != nil {
		return rules.AdmissionDecision{}, err
	}
	var stored rules.AdmissionDecision
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var err error
		stored, err = s.prepareSourceUpload(ctx, tx, owner, req)
		return err
	})
	return stored, err
}

func (s *Store) prepareSourceUpload(ctx context.Context, tx pgx.Tx, owner batch.Owner, req batch.SourcePreparation) (rules.AdmissionDecision, error) {
	u := req.Facts.Upload
	var id, digest, state string
	err := tx.QueryRow(ctx, `SELECT upload_id,envelope_digest,state FROM batch_uploads
        WHERE uid=$1 AND engine_epoch=$2 AND (content_id=$3 OR upload_id=$4) ORDER BY upload_id LIMIT 1`,
		owner.ID, owner.Epoch, u.ContentID, u.UploadID).Scan(&id, &digest, &state)
	if err == nil {
		return replayPreparation(ctx, tx, owner, u.ConversationID, u.PrivacyGeneration, id, state, req.Digest == digest)
	}
	if !errors.Is(err, pgx.ErrNoRows) {
		return rules.AdmissionDecision{}, err
	}
	held, _, _, err := heldAdmission(ctx, tx, owner, u.ContentID)
	if err != nil {
		return rules.AdmissionDecision{}, err
	}
	if held.Digest != "" {
		return rules.AdmissionDecision{}, batch.ErrCoalescingCustody
	}
	aliases, err := confirmAliases(ctx, tx, req)
	if err != nil {
		return rules.AdmissionDecision{}, err
	}
	decision := rules.DecideAdmissionWithAliases(req.Facts, req.Digest, aliases)
	if decision.Disposition != rules.Accepted {
		return decision, nil
	}
	if validationErr := validatePreparation(owner.ID, u, decision); validationErr != nil {
		return rules.AdmissionDecision{}, validationErr
	}
	stored, err := prepare(ctx, tx, owner, u, decision)
	if err != nil {
		return rules.AdmissionDecision{}, err
	}
	if err := persistSourceIdentities(ctx, tx, req, stored); err != nil {
		return rules.AdmissionDecision{}, err
	}
	return stored, s.enqueueReuseRecovery(ctx, tx, owner, stored, req.Recovery)
}

func confirmAliases(ctx context.Context, tx pgx.Tx, req batch.SourcePreparation) (map[string]rules.AdmissionUnit, error) {
	aliases := make(map[string]rules.AdmissionUnit, len(req.Aliases))
	now, err := databaseNow(ctx, tx)
	if err != nil {
		return nil, err
	}
	for _, unit := range req.Facts.Upload.Units {
		key := req.Keys[unit.Key.SegmentID]
		if key != "" && !validSourceDigest(key) {
			return nil, batch.ErrSourceAliasChanged
		}
		proposal, ok := req.Aliases[unit.Key.SegmentID]
		if !ok {
			continue
		}
		if proposal.Source.Key != key || proposal.Source.Unit.Key != unit.Key ||
			proposal.Source.Unit.Audio != unit.Audio || proposal.Proof == "" {
			return nil, batch.ErrSourceAliasChanged
		}
		proposal.Source.Unit = unit
		canonical, err := readSourceCanonical(ctx, tx, proposal.Source)
		if err != nil {
			return nil, err
		}
		reserved, err := sourceStagesReserved(ctx, tx, unit, proposal.ResultObject, rules.SourceDependencies(unit, canonical))
		if err != nil {
			return nil, err
		}
		var exists bool
		err = tx.QueryRow(ctx, `SELECT EXISTS (SELECT 1 FROM batch_units WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3)`,
			unit.Key.OwnerID, unit.Key.Epoch, unit.Key.SegmentID).Scan(&exists)
		if err != nil {
			return nil, err
		}
		alias, err := batch.ConfirmSourceAlias(proposal, batch.SourceAliasPrepareFacts{
			Canonical: canonical, Now: now, ExistingAliasUnit: exists, OwnArtifactsReserved: reserved, AuthorityVerified: true,
		}, true)
		if err != nil {
			return nil, err
		}
		aliases[unit.Key.SegmentID] = alias
	}
	if len(aliases) != len(req.Aliases) {
		return nil, batch.ErrSourceAliasChanged
	}
	return aliases, nil
}

func persistSourceIdentities(ctx context.Context, tx pgx.Tx, req batch.SourcePreparation, stored rules.AdmissionDecision) error {
	for _, item := range stored.Units {
		u := item.Unit
		key := req.Keys[u.Key.SegmentID]
		if key == "" {
			continue
		}
		if _, err := tx.Exec(ctx, `INSERT INTO batchreuse_source_keys(uid,engine_epoch,unit_id,source_key) VALUES ($1,$2,$3,$4)`,
			u.Key.OwnerID, u.Key.Epoch, u.Key.SegmentID, key); err != nil {
			return err
		}
		if alias, ok := req.Aliases[u.Key.SegmentID]; ok {
			if _, err := tx.Exec(ctx, `INSERT INTO batchreuse_source_aliases
                (uid,engine_epoch,unit_id,source_key,version,canonical_unit,marker_receipt,dependencies)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8)`, u.Key.OwnerID, u.Key.Epoch, u.Key.SegmentID,
				key, alias.Marker.Version, alias.Marker.CanonicalSegmentID, item.Result, u.SourceConversationIDs); err != nil {
				return err
			}
		}
		// Delete only reservations transferred into the ordinary artifact inventory.
		if _, err := tx.Exec(ctx, `DELETE FROM batchreuse_source_stages r USING batch_artifacts a
            WHERE r.uid=$1 AND r.engine_epoch=$2 AND r.unit_id=$3 AND a.uid=r.uid AND a.engine_epoch=r.engine_epoch
                AND a.unit_id=r.unit_id AND a.kind=r.kind AND a.object_ref=r.object_ref AND a.generation=r.generation`,
			u.Key.OwnerID, u.Key.Epoch, u.Key.SegmentID); err != nil {
			return err
		}
	}
	return nil
}

func (s *Store) enqueueReuseRecovery(ctx context.Context, tx pgx.Tx, owner batch.Owner, stored rules.AdmissionDecision, recovery queue.NewJob) error {
	if stored.Disposition != rules.Accepted || stored.UploadID != recovery.Subject {
		return nil
	}
	if s.queue == nil {
		return ErrQueueWiring
	}
	if recovery.Tenant != owner.ID || recovery.Kind != batch.AdmissionRecoveryKind || !recovery.Initializing {
		return ErrScope
	}
	return s.queue.EnqueueBatchTx(ctx, tx, owner.ID, []queue.NewJob{recovery})
}
