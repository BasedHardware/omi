package batchstore

import (
	"context"
	"errors"
	"slices"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// LoadCompletion gathers the upload and sibling receipts under the owner lock.
// A follow-up adapter adds the Firestore readiness and canonical output facts.
func (s *Store) LoadCompletion(ctx context.Context, g queue.Guarded, owner batch.Owner, uploadID string, sequence int64) (batch.CompletionSnapshot, error) {
	if err := g.Err(); err != nil {
		return batch.CompletionSnapshot{}, err
	}
	if err := validOwner(g.Tenant(), owner); err != nil || sequence <= 0 {
		return batch.CompletionSnapshot{}, ErrScope
	}
	var snapshot batch.CompletionSnapshot
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var err error
		snapshot, err = readCompletion(ctx, tx, owner, uploadID, sequence)
		return err
	})
	return snapshot, err
}

func readCompletion(ctx context.Context, tx pgx.Tx, owner batch.Owner, uploadID string, sequence int64) (batch.CompletionSnapshot, error) {
	var s batch.CompletionSnapshot
	var content string
	var generation int64
	var count int
	var state string
	var upload *batch.Upload
	err := tx.QueryRow(ctx, `SELECT i.projection_envelope,i.content_id,i.privacy_generation,i.unit_count,i.state
        FROM batch_uploads i JOIN batch_units u USING(uid,engine_epoch,upload_id)
        JOIN batch_owners o USING(uid,engine_epoch)
        WHERE i.uid=$1 AND i.engine_epoch=$2 AND i.upload_id=$3 AND u.log_sequence=$4 AND o.projected_sequence >= $4`,
		owner.ID, owner.Epoch, uploadID, sequence).Scan(&upload, &content, &generation, &count, &state)
	if err != nil {
		return s, absent(err)
	}
	if upload == nil || content == "" {
		return s, batch.ErrProjectionInvariant
	}
	now, err := databaseNow(ctx, tx)
	if err != nil {
		return s, err
	}
	upload.OwnerID, upload.Epoch, upload.UploadID, upload.ContentID, upload.PrivacyGeneration = owner.ID, owner.Epoch, uploadID, content, generation
	s.Authority = batch.Authority{Owner: owner, UploadID: uploadID, ContentID: content, PrivacyGeneration: generation}
	s.SeenSequence, s.StatusVersion = sequence, sequence
	s.Poll = rules.PhonePollInput{Found: true, OwnerMatches: true, GenerationMatches: state == "admitted", Privacy: rules.PollPrivacyClear,
		JobID: uploadID, Lane: upload.Lane, TotalFiles: upload.TotalFiles, Now: now}
	s.Usage = rules.UsageInput{Now: now, RetentionSeconds: (45 * 24 * time.Hour).Seconds()}
	s.Settlement.Upload = *upload
	err = loadSiblings(ctx, tx, &s, count)
	return s, err
}

func loadSiblings(ctx context.Context, tx pgx.Tx, s *batch.CompletionSnapshot, count int) error {
	auth := &s.Authority
	rows, err := tx.Query(ctx, `SELECT envelope,state,result,projection_settlement,suppressed_parts,conversation_ids
        FROM batch_units WHERE uid=$1 AND engine_epoch=$2 AND upload_id=$3 ORDER BY ordinal`,
		auth.Owner.ID, auth.Owner.Epoch, auth.UploadID)
	if err != nil {
		return err
	}
	var unit batch.Unit
	var state rules.UnitState
	var result *batch.ResultReceipt
	var projection *projectionSettlement
	var suppressed []int32
	var subjects []string
	_, err = pgx.ForEachRow(rows, []any{&unit, &state, &result, &projection, &suppressed, &subjects}, func() error {
		sibling := completionSibling(unit, state, result, projection, suppressed)
		s.Settlement.Upload.Units = append(s.Settlement.Upload.Units, unit)
		s.Settlement.Siblings = append(s.Settlement.Siblings, sibling)
		s.Poll.Siblings = append(s.Poll.Siblings, rules.PollSibling{State: state, Recovery: sibling.Recovery, AudioErased: sibling.Erased})
		auth.ConversationIDs = append(auth.ConversationIDs, subjects...)
		return nil
	})
	if err != nil {
		return err
	}
	slices.Sort(auth.ConversationIDs)
	auth.ConversationIDs = slices.Compact(auth.ConversationIDs)
	if len(s.Settlement.Siblings) != count {
		s.Poll.GenerationMatches = false
	}
	return nil
}

func completionSibling(unit batch.Unit, state rules.UnitState, result *batch.ResultReceipt, projection *projectionSettlement, suppressed []int32) rules.CompletionSibling {
	s := rules.CompletionSibling{
		Sibling:         rules.Sibling{SegmentID: unit.Key.SegmentID, State: state, Erased: state == rules.Fenced},
		BindingVerified: true, WorkerResult: result != nil, EntryPresent: state == rules.Committed,
	}
	if result != nil {
		s.Outcome, s.SpeechSeconds = result.Outcome, result.SpeechSeconds
	}
	if projection == nil {
		return s
	}
	s.Projected, s.Parts = projection.State, projection.Parts
	s.Erased = s.Erased || projection.State == rules.ProjectionFenced
	if projection.State == rules.ProjectionHeld {
		s.Recovery = rules.RecoveryHeld
	}
	s.Ready = projection.State == rules.ProjectionProjected
	for i, part := range projection.Parts {
		var receipt rules.CompletionPart
		if slices.Contains(suppressed, int32(i)) {
			receipt.Disposition = rules.PartSourceDeleted
		} else if part.ConversationID != "" {
			receipt.Outputs = []rules.VisibleOutput{{ConversationID: part.ConversationID}}
		}
		s.Receipts = append(s.Receipts, receipt)
	}
	if s.Outcome == rules.Silence && s.SpeechSeconds != nil && *s.SpeechSeconds == 0 &&
		len(s.Receipts) == 1 && len(s.Receipts[0].Outputs) == 0 && len(suppressed) == 0 {
		s.StrictSilence = result.VAD != nil && result.VAD.State == "measured" && result.VAD.SpeechSamples == 0
	}
	return s
}

// SuppressFollowup durably records the deletion, independently of Firestore
// assignment receipts that can no longer be read under the privacy fence.
func (s *Store) SuppressFollowup(ctx context.Context, g queue.Guarded, key batch.UnitKey, index int) error {
	if err := g.Err(); err != nil {
		return err
	}
	owner := ownerOf(key)
	if err := validOwner(g.Tenant(), owner); err != nil || index < 0 || index >= 128 {
		return ErrScope
	}
	return s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		tag, err := tx.Exec(ctx, `UPDATE batch_units SET suppressed_parts=array_append(suppressed_parts,$4)
            WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3 AND $4 < jsonb_array_length(projection_settlement->'Parts')
            AND NOT $4=ANY(suppressed_parts)`, owner.ID, owner.Epoch, key.SegmentID, index)
		if err != nil || tag.RowsAffected() == 1 {
			return err
		}
		var already bool
		err = tx.QueryRow(ctx, `SELECT $4=ANY(suppressed_parts) FROM batch_units
            WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3`, owner.ID, owner.Epoch, key.SegmentID, index).Scan(&already)
		if errors.Is(err, pgx.ErrNoRows) || already {
			return nil
		}
		if err != nil {
			return err
		}
		return ErrScope
	})
}

// AcknowledgeRetention makes exact unit generations eligible for cleanup only
// after full completion. Retention workers still check their existing fence.
func (s *Store) AcknowledgeRetention(ctx context.Context, g queue.Guarded, receipt batch.CompletionReceipt, key batch.UnitKey) error {
	if err := g.Err(); err != nil {
		return err
	}
	owner := ownerOf(key)
	if err := validOwner(g.Tenant(), owner); err != nil || owner != receipt.Authority.Owner ||
		receipt.Decision.Partial || !slices.Contains(receipt.Decision.RetentionIDs, key.SegmentID) {
		return ErrScope
	}
	return s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		if err := unitWriteFence(ctx, tx, key); err != nil {
			if errors.Is(err, queue.ErrErased) || errors.Is(err, queue.ErrAbsent) {
				return nil
			}
			return err
		}
		_, err := tx.Exec(ctx, `UPDATE batch_artifacts a SET cleanup_after=COALESCE(a.cleanup_after,clock_timestamp())
            FROM batch_units u WHERE a.uid=$1 AND a.engine_epoch=$2 AND a.unit_id=$3 AND u.uid=a.uid
            AND u.engine_epoch=a.engine_epoch AND u.unit_id=a.unit_id AND u.upload_id=$4 AND a.privacy_generation=$5
            AND NOT (a.kind='archive' AND EXISTS (
                SELECT 1 FROM batch_units other WHERE other.uid=u.uid AND other.engine_epoch=u.engine_epoch
                AND other.upload_id=u.upload_id AND cardinality(other.suppressed_parts)>0))`,
			owner.ID, owner.Epoch, key.SegmentID, receipt.Authority.UploadID, receipt.Authority.PrivacyGeneration)
		return err
	})
}
