package batchstore

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var _ batch.DrainPreparer = (*Store)(nil)

// RecordCoalescingScan publishes a completed scanner pass. Extended reader
// proof is independently verified by the scanner and expires with its roster.
func (s *Store) RecordCoalescingScan(ctx context.Context, scannedAt, readersUntil time.Time) error {
	var until *time.Time
	if readersUntil.After(scannedAt) {
		until = &readersUntil
	}
	_, err := s.pool.Exec(ctx, `UPDATE batchreuse_coalesce_readiness SET last_healthy_scan=$1,extended_readers_until=$2
        WHERE singleton AND (last_healthy_scan IS NULL OR last_healthy_scan <= $1) AND $1 <= clock_timestamp()`, scannedAt, until)
	return err
}

// CoalescingDue is a scanner cursor entry containing only a group address.
type CoalescingDue struct {
	Owner   batch.Owner
	GroupID string
	ScanAt  time.Time
}

// DueCoalescing scans a bounded page in deadline order. Producer-off sweeps
// also see unexpired holding groups. Each claim rechecks all owner fences.
func (s *Store) DueCoalescing(ctx context.Context, before time.Time, enabled bool, after CoalescingDue, limit int) ([]CoalescingDue, error) {
	if limit < 1 {
		return nil, ErrScope
	}
	rows, err := s.pool.Query(ctx, `SELECT uid,engine_epoch,group_id,scan_at FROM batchreuse_coalesce_groups
        WHERE NOT quota_released AND (scan_at <= $1 OR (NOT $2 AND state='holding'))
          AND (scan_at,uid,engine_epoch,group_id) > ($3,$4,$5,$6)
        ORDER BY scan_at,uid,engine_epoch,group_id LIMIT $7`, before, enabled,
		after.ScanAt, after.Owner.ID, after.Owner.Epoch, after.GroupID, min(limit, 64))
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (CoalescingDue, error) {
		var group CoalescingDue
		err := row.Scan(&group.Owner.ID, &group.Owner.Epoch, &group.GroupID, &group.ScanAt)
		return group, err
	})
}

// ClaimCoalescing seals a current group and pins its member order, mode and lease.
func (s *Store) ClaimCoalescing(ctx context.Context, a queue.Admitting, owner batch.Owner, groupID string, enabled bool) (batch.CoalescingDrain, bool, error) {
	if err := liveAdmission(a, owner); err != nil {
		return batch.CoalescingDrain{}, false, err
	}
	var claim batch.CoalescingDrain
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var err error
		claim, err = claimCoalescing(ctx, tx, owner, groupID, enabled)
		return err
	})
	return claim, claim.Token != "", err
}

func claimCoalescing(ctx context.Context, tx pgx.Tx, owner batch.Owner, groupID string, enabled bool) (batch.CoalescingDrain, error) {
	g, err := loadCoalescingGroup(ctx, tx, owner, groupID)
	if err != nil {
		return batch.CoalescingDrain{}, err
	}
	now, err := databaseNow(ctx, tx)
	if err != nil {
		return batch.CoalescingDrain{}, err
	}
	members, allBound, err := loadCoalescingMembers(ctx, tx, owner, g)
	if err != nil || !allBound || len(members) == 0 {
		return batch.CoalescingDrain{}, err
	}
	auth := batch.Authority{Owner: owner, PrivacyGeneration: g.generation, ConversationIDs: []string{g.target}}
	claim := batch.CoalescingDrain{
		Authority: auth,
		GroupID:   groupID, State: rules.CoalesceSealed, Mode: rules.CoalesceMerged, Members: members,
	}
	merged, err := claim.Batches()
	if err != nil {
		return batch.CoalescingDrain{}, err
	}
	var mergedExists bool
	if readErr := tx.QueryRow(ctx, `SELECT EXISTS(SELECT 1 FROM batch_uploads WHERE uid=$1 AND engine_epoch=$2 AND content_id=$3)`,
		owner.ID, owner.Epoch, merged[0].ContentID).Scan(&mergedExists); readErr != nil {
		return batch.CoalescingDrain{}, readErr
	}
	mode, ok := rules.CoalesceSeal(g.facts, now, enabled, mergedExists)
	if !ok {
		return batch.CoalescingDrain{}, nil
	}
	if checkErr := checkCoalescingMembers(ctx, tx, claim); checkErr != nil {
		return batch.CoalescingDrain{}, checkErr
	}
	token := make([]byte, 16)
	if _, randomErr := rand.Read(token); randomErr != nil {
		return batch.CoalescingDrain{}, randomErr
	}
	claim.Token, claim.Mode, claim.LeaseUntil = hex.EncodeToString(token), mode, now.Add(rules.CoalesceLease)
	_, err = tx.Exec(ctx, `UPDATE batchreuse_coalesce_groups SET state='sealed',drain_mode=$4, token=$5,
        lease_until=$6,scan_at=$6 WHERE uid=$1 AND engine_epoch=$2 AND group_id=$3`,
		owner.ID, owner.Epoch, groupID, claim.Mode, claim.Token, claim.LeaseUntil)
	return claim, err
}

func loadCoalescingMembers(ctx context.Context, tx pgx.Tx, owner batch.Owner, g coalescingGroup) ([]batch.CoalescingMember, bool, error) {
	rows, err := tx.Query(ctx, `SELECT content_id,upload_id,subjects,ledger_bound,lane,priority,source_id,pack_uri,pack_generation,
        argument_bytes,raw_bytes,encoded_bytes,filename_digests,capture_start,capture_end,capture_seconds,source_frames,
        original_units,language,entitlement,policy_id,frozen_policy
        FROM batchreuse_coalesce_members WHERE uid=$1 AND engine_epoch=$2 AND group_id=$3 ORDER BY capture_start,content_id`,
		owner.ID, owner.Epoch, g.id)
	if err != nil {
		return nil, false, err
	}
	allBound := true
	members, err := pgx.CollectRows(rows, func(row pgx.CollectableRow) (batch.CoalescingMember, error) {
		auth := batch.Authority{Owner: owner, PrivacyGeneration: g.generation}
		m := batch.CoalescingMember{Authority: auth, Target: g.target}
		var bound bool
		p := &m.Packing
		scanErr := row.Scan(&m.ContentID, &m.UploadID, &m.ConversationIDs, &bound, &m.Lane, &m.Priority, &m.SourceID,
			&m.Raw.URI, &m.Raw.Generation, &p.ArgumentBytes, &p.RawBytes, &p.EncodedBytes, &p.FilenameDigests,
			&p.Start, &p.End, &p.Seconds, &p.SourceFrames, &p.OriginalUnits, &m.Language, &m.Entitlement, &m.PolicyID, &m.FrozenPolicy)
		allBound = allBound && bound
		return m, scanErr
	})
	return members, allBound, err
}

func checkCoalescingMembers(ctx context.Context, tx pgx.Tx, claim batch.CoalescingDrain) error {
	if err := checkIntakeFence(ctx, tx, claim.Owner, claim.PrivacyGeneration, "", "", nil); err != nil {
		return err
	}
	for _, m := range claim.Members {
		if err := checkSubjects(ctx, tx, claim.Owner, m.UploadID, m.ConversationIDs); err != nil {
			return err
		}
	}
	return nil
}

func liveCoalescingDrain(ctx context.Context, tx pgx.Tx, claim batch.CoalescingDrain) (batch.CoalescingDrain, error) {
	g, err := loadCoalescingGroup(ctx, tx, claim.Owner, claim.GroupID)
	if err != nil {
		return batch.CoalescingDrain{}, err
	}
	auth := batch.Authority{Owner: claim.Owner, PrivacyGeneration: g.generation, ConversationIDs: []string{g.target}}
	current := batch.CoalescingDrain{
		Authority: auth,
		GroupID:   g.id, Token: g.token, State: g.facts.State, Mode: g.facts.Mode, LeaseUntil: g.facts.LeaseUntil,
	}
	now, err := databaseNow(ctx, tx)
	if err != nil {
		return batch.CoalescingDrain{}, err
	}
	if !claim.Allows(current, now) {
		return batch.CoalescingDrain{}, batch.ErrCoalescingCustody
	}
	members, bound, err := loadCoalescingMembers(ctx, tx, claim.Owner, g)
	if err != nil {
		return batch.CoalescingDrain{}, err
	}
	if !bound {
		return batch.CoalescingDrain{}, batch.ErrCoalescingCustody
	}
	current.Members = members
	return current, checkCoalescingMembers(ctx, tx, current)
}

// PrepareDrain checks the still-current claim and exact held receipt within the
// same transaction that reserves the immutable sibling set and recovery job.
func (s *Store) PrepareDrain(ctx context.Context, a queue.Admitting, upload batch.Upload, decision rules.AdmissionDecision, recovery queue.NewJob, claim batch.CoalescingDrain) (rules.AdmissionDecision, error) {
	if err := liveAdmission(a, claim.Owner); err != nil {
		return rules.AdmissionDecision{}, err
	}
	if upload.OwnerID != claim.Owner.ID || upload.Epoch != claim.Owner.Epoch || upload.PrivacyGeneration != claim.PrivacyGeneration {
		return rules.AdmissionDecision{}, batch.ErrCoalescingCustody
	}
	var stored rules.AdmissionDecision
	err := s.ownerTx(ctx, claim.Owner, false, func(tx pgx.Tx) error {
		current, err := liveCoalescingDrain(ctx, tx, claim)
		if err != nil {
			return err
		}
		if checkErr := verifyDrainUpload(ctx, tx, current, upload); checkErr != nil {
			return checkErr
		}
		if decision.Disposition == rules.CacheHit {
			decision = rules.DecideAdmission(rules.AdmissionInput{Upload: upload}, decision.Digest)
			decision.Disposition = rules.CacheHit
		}
		if validationErr := validatePreparation(claim.Owner.ID, upload, decision); validationErr != nil {
			return validationErr
		}
		stored, err = prepare(ctx, tx, claim.Owner, upload, decision)
		if err != nil {
			return err
		}
		return s.enqueueReuseRecovery(ctx, tx, claim.Owner, stored, recovery)
	})
	return stored, err
}

func verifyDrainUpload(ctx context.Context, tx pgx.Tx, current batch.CoalescingDrain, upload batch.Upload) error {
	if len(current.ConversationIDs) != 1 || current.ConversationIDs[0] != upload.ConversationID {
		return batch.ErrCoalescingCustody
	}
	batches, err := current.Batches()
	if err != nil {
		return err
	}
	for _, candidate := range batches {
		if candidate.ContentID != upload.ContentID || candidate.JobID != upload.UploadID {
			continue
		}
		if current.Mode == rules.CoalesceMerged {
			return nil
		}
		held, group, target, err := heldAdmission(ctx, tx, current.Owner, upload.ContentID)
		if err != nil {
			return err
		}
		if current.ConvertsOriginal(group, target, held.Authority.UploadID, upload.UploadID) {
			return nil
		}
	}
	return batch.ErrCoalescingCustody
}

// FinishCoalescing releases quota once every target has been durably activated
// and attaches the raw packs to the ordinary artifact inventory.
func (s *Store) FinishCoalescing(ctx context.Context, a queue.Admitting, claim batch.CoalescingDrain) error {
	if err := liveAdmission(a, claim.Owner); err != nil {
		return err
	}
	return s.ownerTx(ctx, claim.Owner, false, func(tx pgx.Tx) error {
		current, err := liveCoalescingDrain(ctx, tx, claim)
		if err != nil {
			return err
		}
		batches, err := current.Batches()
		if err != nil {
			return err
		}
		for _, target := range batches {
			if attachErr := attachCoalescingPacks(ctx, tx, current, target); attachErr != nil {
				return attachErr
			}
		}
		_, err = tx.Exec(ctx, `UPDATE batchreuse_coalesce_groups SET state='done', token=NULL, lease_until=NULL,
            quota_released=true, expires_at=clock_timestamp()+interval '45 days'
            WHERE uid=$1 AND engine_epoch=$2 AND group_id=$3`, claim.Owner.ID, claim.Owner.Epoch, claim.GroupID)
		return err
	})
}

func attachCoalescingPacks(ctx context.Context, tx pgx.Tx, claim batch.CoalescingDrain, target batch.CoalescingBatch) error {
	key := batch.UnitKey{OwnerID: claim.Owner.ID, Epoch: claim.Owner.Epoch}
	if err := tx.QueryRow(ctx, `SELECT u.unit_id FROM batch_units u JOIN batch_uploads i USING(uid,engine_epoch,upload_id)
        WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.upload_id=$3 AND i.content_id=$4 AND i.state='admitted'
        ORDER BY u.ordinal DESC LIMIT 1`, key.OwnerID, key.Epoch, target.JobID, target.ContentID).Scan(&key.SegmentID); err != nil {
		return absent(err)
	}
	for _, member := range target.Members {
		if err := insertArtifact(ctx, tx, key, claim.PrivacyGeneration, member.Raw, "archive"); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `UPDATE batchreuse_coalesce_members SET target_upload_id=$4
            WHERE uid=$1 AND engine_epoch=$2 AND content_id=$3`, key.OwnerID, key.Epoch, member.ContentID, target.JobID)
		if err != nil {
			return err
		}
	}
	return nil
}

// CurrentCoalescingDrain reloads the sealed membership under its live token.
func (s *Store) CurrentCoalescingDrain(ctx context.Context, a queue.Admitting, claim batch.CoalescingDrain) (batch.CoalescingDrain, error) {
	if err := liveAdmission(a, claim.Owner); err != nil {
		return batch.CoalescingDrain{}, err
	}
	var current batch.CoalescingDrain
	err := s.ownerTx(ctx, claim.Owner, false, func(tx pgx.Tx) error {
		var err error
		current, err = liveCoalescingDrain(ctx, tx, claim)
		return err
	})
	return current, err
}

// UnboundCoalescingMembers gives the scanner the exact holds to bind before
// claiming a group. A producer retry uses the same receipt.
func (s *Store) UnboundCoalescingMembers(ctx context.Context, a queue.Admitting, owner batch.Owner, groupID string) ([]batch.Authority, error) {
	if err := liveAdmission(a, owner); err != nil {
		return nil, err
	}
	rows, err := s.pool.Query(ctx, `SELECT m.content_id,m.upload_id,m.subjects,g.privacy_generation
        FROM batchreuse_coalesce_members m JOIN batchreuse_coalesce_groups g USING(uid,engine_epoch,group_id)
        WHERE m.uid=$1 AND m.engine_epoch=$2 AND m.group_id=$3 AND NOT m.ledger_bound
        ORDER BY m.content_id LIMIT 16`, owner.ID, owner.Epoch, groupID)
	if err != nil {
		return nil, err
	}
	return pgx.CollectRows(rows, func(row pgx.CollectableRow) (batch.Authority, error) {
		auth := batch.Authority{Owner: owner}
		err := row.Scan(&auth.ContentID, &auth.UploadID, &auth.ConversationIDs, &auth.PrivacyGeneration)
		return auth, err
	})
}
