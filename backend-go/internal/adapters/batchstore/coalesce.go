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

var _ batch.CoalescingIngress = (*Store)(nil)

type coalescingGroup struct {
	id, target, token string
	generation        int64
	facts             rules.CoalesceGroupFacts
}

// OfferCoalescing applies the offer rule while ownership, the head and quota are fenced.
func (s *Store) OfferCoalescing(ctx context.Context, a queue.Admitting, offer batch.CoalescingOfferRequest, decide batch.CoalescingOfferRule) (rules.CoalesceDecision, error) {
	owner := offer.Member.Owner
	if err := liveAdmission(a, owner); err != nil {
		return rules.CoalesceDecision{}, err
	}
	var result rules.CoalesceDecision
	err := s.ownerTx(ctx, owner, false, func(tx pgx.Tx) error {
		member := offer.Member
		if err := checkIntakeFence(ctx, tx, owner, member.PrivacyGeneration, member.UploadID, "", nil); err != nil {
			return err
		}
		if err := checkSubjects(ctx, tx, owner, member.UploadID, member.ConversationIDs); err != nil {
			return err
		}
		facts, group, err := offerFacts(ctx, tx, offer)
		if err != nil {
			return err
		}
		result = decide(facts)
		return applyCoalescingOffer(ctx, tx, offer, group.id, result)
	})
	return result, err
}

func liveAdmission(a queue.Admitting, owner batch.Owner) error {
	if err := a.Err(); err != nil {
		return err
	}
	return validOwner(a.Tenant(), owner)
}

func offerFacts(ctx context.Context, tx pgx.Tx, req batch.CoalescingOfferRequest) (rules.CoalesceOfferFacts, coalescingGroup, error) {
	var f rules.CoalesceOfferFacts
	var g coalescingGroup
	m := req.Member
	err := tx.QueryRow(ctx, `SELECT upload_id FROM batchreuse_coalesce_members
        WHERE uid=$1 AND engine_epoch=$2 AND (content_id=$3 OR upload_id=$4)
        UNION ALL SELECT upload_id FROM batch_uploads
        WHERE uid=$1 AND engine_epoch=$2 AND (content_id=$3 OR upload_id=$4) LIMIT 1`,
		m.Owner.ID, m.Owner.Epoch, m.ContentID, m.UploadID).Scan(&f.ExistingJob)
	if err == nil {
		return f, g, nil
	}
	if !errors.Is(err, pgx.ErrNoRows) {
		return f, g, err
	}
	err = tx.QueryRow(ctx, `SELECT COALESCE(last_healthy_scan,'0001-01-01'::timestamptz),
        COALESCE(extended_readers_until > $1,false) FROM batchreuse_coalesce_readiness WHERE singleton FOR UPDATE`,
		req.OfferedAt).Scan(&f.LastHealthyScan, &f.ExtendedReadersReady)
	if err != nil {
		return f, g, err
	}
	err = tx.QueryRow(ctx, `SELECT count(*),count(*) FILTER (WHERE uid=$1)
        FROM batchreuse_coalesce_groups WHERE NOT quota_released`, m.Owner.ID).Scan(&f.GlobalGroups, &f.OwnerGroups)
	if err != nil {
		return f, g, err
	}
	var id string
	err = tx.QueryRow(ctx, `SELECT group_id FROM batchreuse_coalesce_heads
        WHERE uid=$1 AND engine_epoch=$2 AND compatibility_key=$3`, m.Owner.ID, m.Owner.Epoch, req.CompatibilityKey).Scan(&id)
	if errors.Is(err, pgx.ErrNoRows) {
		return f, g, nil
	}
	if err != nil {
		return f, g, err
	}
	g, err = loadCoalescingGroup(ctx, tx, m.Owner, id)
	if err != nil {
		return f, g, err
	}
	if g.generation != m.PrivacyGeneration || g.target != m.Target {
		return f, g, batch.ErrCoalescingCustody
	}
	err = loadCoalescingSpans(ctx, tx, m.Owner, &g)
	f.Group = &g.facts
	return f, g, err
}

func loadCoalescingGroup(ctx context.Context, tx pgx.Tx, owner batch.Owner, id string) (coalescingGroup, error) {
	g := coalescingGroup{id: id}
	var window int64
	err := tx.QueryRow(ctx, `SELECT target_id,privacy_generation,state,profile,window_us,release_by,
        COALESCE(lease_until,'0001-01-01'::timestamptz),COALESCE(drain_mode,''),COALESCE(token,'')
        FROM batchreuse_coalesce_groups WHERE uid=$1 AND engine_epoch=$2 AND group_id=$3`, owner.ID, owner.Epoch, id).
		Scan(&g.target, &g.generation, &g.facts.State, &g.facts.Profile, &window, &g.facts.ReleaseBy, &g.facts.LeaseUntil, &g.facts.Mode, &g.token)
	g.facts.Window = time.Duration(window) * time.Microsecond
	return g, absent(err)
}

func loadCoalescingSpans(ctx context.Context, tx pgx.Tx, owner batch.Owner, group *coalescingGroup) error {
	rows, err := tx.Query(ctx, `SELECT capture_start,capture_end,filename_digests,encoded_bytes,capture_seconds
        FROM batchreuse_coalesce_members WHERE uid=$1 AND engine_epoch=$2 AND group_id=$3`, owner.ID, owner.Epoch, group.id)
	if err != nil {
		return err
	}
	var span rules.CoalesceSpan
	var bytes int
	var seconds float64
	_, err = pgx.ForEachRow(rows, []any{&span.Start, &span.End, &span.FilenameDigests, &bytes, &seconds}, func() error {
		group.facts.Members = append(group.facts.Members, span)
		group.facts.Bytes += bytes
		group.facts.Files += len(span.FilenameDigests)
		group.facts.Seconds += seconds
		return nil
	})
	return err
}

func applyCoalescingOffer(ctx context.Context, tx pgx.Tx, req batch.CoalescingOfferRequest, groupID string, decision rules.CoalesceDecision) error {
	m := req.Member
	switch decision.Action {
	case rules.CoalesceCreate:
		groupID = req.NewGroupID
		if err := insertCoalescingGroup(ctx, tx, req, decision); err != nil {
			return err
		}
	case rules.CoalesceJoin:
	case rules.CoalesceRelease:
		_, err := tx.Exec(ctx, `UPDATE batchreuse_coalesce_groups SET release_by=least(release_by,$4),
            scan_at=least(scan_at,$4) WHERE uid=$1 AND engine_epoch=$2 AND group_id=$3 AND state='holding'`,
			m.Owner.ID, m.Owner.Epoch, groupID, decision.ReleaseBy)
		return err
	case rules.CoalesceBypass, rules.CoalesceWait, rules.CoalesceExisting:
		return nil
	}
	p := m.Packing
	_, err := tx.Exec(ctx, `INSERT INTO batchreuse_coalesce_members
        (uid,engine_epoch,group_id,content_id,upload_id,subjects,accepted_at,lane,priority,source_id,pack_uri,pack_generation,
         argument_bytes,raw_bytes,encoded_bytes,filename_digests,capture_start,capture_end,capture_seconds,source_frames,
         original_units,language,entitlement,policy_id,frozen_policy)
        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21,$22,$23,$24,$25)`,
		m.Owner.ID, m.Owner.Epoch, groupID, m.ContentID, m.UploadID, m.ConversationIDs, req.OfferedAt, m.Lane, m.Priority,
		m.SourceID, m.Raw.URI, m.Raw.Generation, p.ArgumentBytes, p.RawBytes, p.EncodedBytes, p.FilenameDigests,
		p.Start, p.End, p.Seconds, p.SourceFrames, p.OriginalUnits, m.Language, m.Entitlement, m.PolicyID, m.FrozenPolicy)
	return err
}

func insertCoalescingGroup(ctx context.Context, tx pgx.Tx, req batch.CoalescingOfferRequest, decision rules.CoalesceDecision) error {
	m := req.Member
	_, err := tx.Exec(ctx, `INSERT INTO batchreuse_coalesce_groups
        (uid,engine_epoch,group_id,compatibility_key,target_id,privacy_generation,state,profile,window_us,
         first_accepted_at,release_by,scan_at)
        VALUES ($1,$2,$3,$4,$5,$6,'holding',$7,$8,$9,$10,$10)`,
		m.Owner.ID, m.Owner.Epoch, req.NewGroupID, req.CompatibilityKey, m.Target, m.PrivacyGeneration,
		decision.Profile, decision.Window.Microseconds(), req.OfferedAt, decision.ReleaseBy)
	if err != nil {
		return err
	}
	_, err = tx.Exec(ctx, `INSERT INTO batchreuse_coalesce_heads(uid,engine_epoch,compatibility_key,group_id)
        VALUES ($1,$2,$3,$4) ON CONFLICT (uid,engine_epoch,compatibility_key) DO UPDATE SET group_id=excluded.group_id`,
		m.Owner.ID, m.Owner.Epoch, req.CompatibilityKey, req.NewGroupID)
	return err
}

// HeldAdmission reads the original accepted handle and its stable ledger proof.
func (s *Store) HeldAdmission(ctx context.Context, a queue.Admitting, auth batch.Authority) (batch.AdmissionReceipt, bool, error) {
	if err := liveAdmission(a, auth.Owner); err != nil {
		return batch.AdmissionReceipt{}, false, err
	}
	var result batch.AdmissionReceipt
	err := s.ownerTx(ctx, auth.Owner, false, func(tx pgx.Tx) error {
		var err error
		result, _, _, err = heldAdmission(ctx, tx, auth.Owner, auth.ContentID)
		if err != nil || result.Digest == "" {
			return err
		}
		if result.Authority.PrivacyGeneration != auth.PrivacyGeneration {
			return batch.ErrCoalescingCustody
		}
		if err := checkIntakeFence(ctx, tx, auth.Owner, auth.PrivacyGeneration, result.Authority.UploadID, "", nil); err != nil {
			return err
		}
		return checkSubjects(ctx, tx, auth.Owner, result.Authority.UploadID, result.Authority.ConversationIDs)
	})
	return result, result.Digest != "", err
}

func heldAdmission(ctx context.Context, tx pgx.Tx, owner batch.Owner, content string) (batch.AdmissionReceipt, string, string, error) {
	auth := batch.Authority{Owner: owner, ContentID: content}
	var accepted time.Time
	var group, target string
	err := tx.QueryRow(ctx, `SELECT m.upload_id,m.subjects,m.accepted_at,m.group_id,g.privacy_generation,
        COALESCE(m.target_upload_id,'') FROM batchreuse_coalesce_members m JOIN batchreuse_coalesce_groups g USING(uid,engine_epoch,group_id)
        WHERE m.uid=$1 AND m.engine_epoch=$2 AND m.content_id=$3`, owner.ID, owner.Epoch, content).
		Scan(&auth.UploadID, &auth.ConversationIDs, &accepted, &group, &auth.PrivacyGeneration, &target)
	if errors.Is(err, pgx.ErrNoRows) {
		return batch.AdmissionReceipt{}, "", "", nil
	}
	return batch.AdmissionReceipt{Authority: auth, Digest: "coalesced-v1:" + group, Accepted: accepted}, group, target, err
}

// BindHeldAdmission enables drain eligibility after the public receipt is durable.
func (s *Store) BindHeldAdmission(ctx context.Context, a queue.Admitting, receipt batch.AdmissionReceipt) error {
	auth := receipt.Authority
	if err := liveAdmission(a, auth.Owner); err != nil {
		return err
	}
	return s.ownerTx(ctx, auth.Owner, false, func(tx pgx.Tx) error {
		held, _, _, err := heldAdmission(ctx, tx, auth.Owner, auth.ContentID)
		if err != nil {
			return err
		}
		if held.Digest == "" || held.Digest != receipt.Digest || held.Authority.UploadID != auth.UploadID ||
			held.Authority.PrivacyGeneration != auth.PrivacyGeneration || !slices.Equal(held.Authority.ConversationIDs, auth.ConversationIDs) {
			return batch.ErrCoalescingCustody
		}
		if fenceErr := checkIntakeFence(ctx, tx, auth.Owner, auth.PrivacyGeneration, auth.UploadID, "", nil); fenceErr != nil {
			return fenceErr
		}
		if subjectErr := checkSubjects(ctx, tx, auth.Owner, auth.UploadID, auth.ConversationIDs); subjectErr != nil {
			return subjectErr
		}
		_, err = tx.Exec(ctx, `UPDATE batchreuse_coalesce_members SET ledger_bound=true
            WHERE uid=$1 AND engine_epoch=$2 AND content_id=$3`, auth.Owner.ID, auth.Owner.Epoch, auth.ContentID)
		return err
	})
}
