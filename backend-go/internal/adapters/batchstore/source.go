package batchstore

import (
	"context"
	"encoding/hex"
	"errors"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgtype"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

var _ batch.SourceLookup = (*Store)(nil)

// SourcePrimaryReceipt records the stable projection evidence for a canonical unit.
type SourcePrimaryReceipt struct {
	Primary    rules.SourcePrimary
	Projection rules.SourceProjection
	Parts      []rules.SourceProjection
}

// PublishSourcePrimary records the completion witness from the guarded
// projection/ledger writer. The immutable unit, key and result are read from SQL.
func (s *Store) PublishSourcePrimary(ctx context.Context, g queue.Guarded, receipt SourcePrimaryReceipt) error {
	p := receipt.Primary
	owner := ownerOf(p.Unit)
	if err := g.Err(); err != nil {
		return err
	}
	if err := validOwner(g.Tenant(), owner); err != nil {
		return err
	}
	if !validSourceDigest(p.SourceKey) || p.ExpiresAt.IsZero() || !rules.ValidSourceDependencies(p.ConversationIDs) {
		return ErrScope
	}
	return s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		if err := unitWriteFence(ctx, tx, p.Unit); err != nil {
			return err
		}
		if err := checkSubjects(ctx, tx, owner, "", p.ConversationIDs); err != nil {
			return err
		}
		tag, err := tx.Exec(ctx, `INSERT INTO batchreuse_source_primaries
            (uid,engine_epoch,source_key,unit_id,privacy_generation,complete,expires_at,dependencies,projection,parts)
            SELECT u.uid,u.engine_epoch,k.source_key,u.unit_id,u.privacy_generation,$6,$7,$8,$9,$10
            FROM batch_units u JOIN batchreuse_source_keys k USING(uid,engine_epoch,unit_id)
            WHERE u.uid=$1 AND u.engine_epoch=$2 AND u.unit_id=$3 AND k.source_key=$4 AND u.privacy_generation=$5
                AND u.state='committed' AND NOT EXISTS (SELECT 1 FROM batchreuse_source_aliases a
                    WHERE a.uid=u.uid AND a.engine_epoch=u.engine_epoch AND a.unit_id=u.unit_id)
            ON CONFLICT (uid,engine_epoch,source_key) DO UPDATE SET unit_id=excluded.unit_id,
                privacy_generation=excluded.privacy_generation,complete=excluded.complete,expires_at=excluded.expires_at,
                dependencies=excluded.dependencies,projection=excluded.projection,parts=excluded.parts
            WHERE batchreuse_source_primaries.unit_id=excluded.unit_id
                OR batchreuse_source_primaries.expires_at<=clock_timestamp()`,
			owner.ID, owner.Epoch, p.Unit.SegmentID, p.SourceKey, p.PrivacyGeneration,
			p.Complete, p.ExpiresAt, nonNilSubjects(p.ConversationIDs), receipt.Projection, nonNilParts(receipt.Parts))
		if err != nil {
			return err
		}
		if tag.RowsAffected() != 1 {
			return ErrConflict
		}
		return nil
	})
}

func nonNilParts(parts []rules.SourceProjection) []rules.SourceProjection {
	if parts == nil {
		return []rules.SourceProjection{}
	}
	return parts
}

func nonNilSubjects(ids []string) []string {
	if ids == nil {
		return []string{}
	}
	return ids
}

// LookupSource reads a coherent snapshot under the same owner lock preparation
// will use. The admission shell checks the live Firestore ledger separately.
func (s *Store) LookupSource(ctx context.Context, a queue.Admitting, source rules.SourceIdentity) (rules.SourceCanonical, error) {
	owner := ownerOf(source.Unit.Key)
	if err := liveAdmission(a, owner); err != nil {
		return rules.SourceCanonical{}, err
	}
	var canonical rules.SourceCanonical
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		var err error
		canonical, err = readSourceCanonical(ctx, tx, source)
		return err
	})
	return canonical, err
}

func readSourceCanonical(ctx context.Context, tx pgx.Tx, source rules.SourceIdentity) (rules.SourceCanonical, error) {
	var c rules.SourceCanonical
	owner := ownerOf(source.Unit.Key)
	p := &c.Primary
	p.Unit.OwnerID, p.Unit.Epoch = owner.ID, owner.Epoch
	var result *batch.ResultReceipt
	var capture float64
	err := tx.QueryRow(ctx, `SELECT p.unit_id,p.source_key,p.privacy_generation,p.complete,p.expires_at,p.dependencies,
        p.projection,p.parts,u.envelope,u.capture_at_s,u.state,u.result,u.log_sequence IS NOT NULL,u.conversation_ids,
        i.upload_id,i.content_id,k.source_key,
        EXISTS(SELECT 1 FROM batchreuse_source_aliases a WHERE a.uid=u.uid AND a.engine_epoch=u.engine_epoch AND a.unit_id=u.unit_id)
        FROM batchreuse_source_primaries p JOIN batch_units u USING(uid,engine_epoch,unit_id)
        JOIN batchreuse_source_keys k USING(uid,engine_epoch,unit_id) JOIN batch_uploads i USING(uid,engine_epoch,upload_id)
        WHERE p.uid=$1 AND p.engine_epoch=$2 AND p.source_key=$3 AND i.state='admitted' AND i.content_id IS NOT NULL`,
		owner.ID, owner.Epoch, source.Key).Scan(&p.Unit.SegmentID, &p.SourceKey, &p.PrivacyGeneration, &p.Complete,
		&p.ExpiresAt, &p.ConversationIDs, &c.Projection, &c.Parts, &c.Identity.Unit, &capture, &c.State, &result,
		&c.ResultMatchesLog, &c.ConversationIDs, &c.BindingJobID, &c.ContentID, &c.Identity.Key, &c.Alias)
	if errors.Is(err, pgx.ErrNoRows) {
		return rules.SourceCanonical{}, nil
	}
	if err != nil {
		return rules.SourceCanonical{}, err
	}
	c.Identity.Unit.Position.CaptureAt = capture
	if result == nil || !p.Complete {
		return c, nil
	}
	c.Result, c.BindingOwnerID, c.LedgerJobID, c.LedgerStatus = *result, owner.ID, c.BindingJobID, "completed"
	deps := rules.SourceDependencies(source.Unit, c)
	if subjectErr := checkSubjects(ctx, tx, owner, c.BindingJobID, deps); subjectErr != nil {
		return rules.SourceCanonical{}, subjectErr
	}
	c.AudioArtifact, err = readSourceArtifact(ctx, tx, p.Unit, c.Identity.Unit.Audio, "input")
	if err != nil {
		return rules.SourceCanonical{}, err
	}
	c.ResultArtifact, err = readSourceArtifact(ctx, tx, p.Unit, c.Result.Object, "result")
	return c, err
}

func readSourceArtifact(ctx context.Context, tx pgx.Tx, key batch.UnitKey, ref batch.ObjectRef, kind string) (rules.SourceArtifact, error) {
	var artifact rules.SourceArtifact
	var cleanup pgtype.Timestamptz
	err := tx.QueryRow(ctx, `SELECT uid,object_ref,generation,privacy_generation,cleanup_after FROM batch_artifacts
        WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3 AND object_ref=$4 AND generation=$5 AND kind=$6 AND deleted_at IS NULL`,
		key.OwnerID, key.Epoch, key.SegmentID, ref.URI, ref.Generation, kind).
		Scan(&artifact.OwnerID, &artifact.Ref.URI, &artifact.Ref.Generation, &artifact.PrivacyGeneration, &cleanup)
	artifact.CleanupAfter = cleanup.Time
	if errors.Is(err, pgx.ErrNoRows) {
		return rules.SourceArtifact{}, nil
	}
	return artifact, err
}

// ReserveSourceStage records one exact staged generation before it can be
// attached in preparation. The producer must authenticate the object's owner
// and generation before reserving it.
func (s *Store) ReserveSourceStage(ctx context.Context, a queue.Admitting, unit batch.Unit, ref batch.ObjectRef, kind string) error {
	owner := ownerOf(unit.Key)
	if err := liveAdmission(a, owner); err != nil {
		return err
	}
	if !rules.ValidObject(ref) || unit.UploadID == "" || unit.Key.SegmentID == "" || (kind != "input" && kind != "result") {
		return ErrScope
	}
	return s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		if err := checkIntakeFence(ctx, tx, owner, unit.PrivacyGeneration, unit.UploadID, "", []rules.AdmissionUnit{{Unit: unit}}); err != nil {
			return err
		}
		_, err := tx.Exec(ctx, `INSERT INTO batchreuse_source_stages
            (uid,engine_epoch,unit_id,upload_id,privacy_generation,dependencies,kind,object_ref,generation)
            VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT DO NOTHING`, owner.ID, owner.Epoch, unit.Key.SegmentID,
			unit.UploadID, unit.PrivacyGeneration, nonNilSubjects(conversationIDs("", unit)), kind, ref.URI, ref.Generation)
		return err
	})
}

func sourceStagesReserved(ctx context.Context, tx pgx.Tx, u batch.Unit, marker batch.ObjectRef, deps []string) (bool, error) {
	var count int
	err := tx.QueryRow(ctx, `SELECT count(*) FROM batchreuse_source_stages
        WHERE uid=$1 AND engine_epoch=$2 AND unit_id=$3 AND upload_id=$4 AND privacy_generation=$5
        AND ((kind='input' AND object_ref=$6 AND generation=$7) OR
             (kind='result' AND object_ref=$8 AND generation=$9 AND dependencies @> $10::text[] COLLATE "C"))`,
		u.Key.OwnerID, u.Key.Epoch, u.Key.SegmentID, u.UploadID, u.PrivacyGeneration, u.Audio.URI,
		u.Audio.Generation, marker.URI, marker.Generation, nonNilSubjects(deps)).Scan(&count)
	return count == 2, err
}

func validSourceDigest(s string) bool {
	decoded, err := hex.DecodeString(s)
	return err == nil && len(decoded) == 32 && hex.EncodeToString(decoded) == s
}
