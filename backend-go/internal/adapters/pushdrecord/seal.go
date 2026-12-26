package pushdrecord

import (
	"context"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Seal closes a drained batch record or returns the persisted refusal.
func (s Store) Seal(ctx context.Context, uid, cid string) (SealOutcome, error) {
	var outcome SealOutcome
	var observation *Observation
	err := s.transaction(ctx, uid, cid, func(tx *docstore.Tx, ref docstore.Ref, fields row, version int64) error {
		outcome, observation = Sealed, nil
		now := epoch(s.Clock.Now())
		switch {
		case fields == nil:
			outcome = Deleted
		case !mayRegister(fields) || fields["record_lane_owner"] == nil:
			outcome = NotBatchOwner
		case s.Config.Held.contains(uid, cid):
			outcome = RepairHold
		case truthy(fields["record_upload_failed"]):
			outcome = UploadFailed
			failedAt := now
			if value := timestamp(fields["record_upload_failed_at"]); value > 0 {
				failedAt = value
			}
			observation = &Observation{UID: uid, CID: cid, Outcome: outcome, Revision: max(1, version), At: failedAt}
		case truthy(fields[sessionsField]):
			outcome = ProducerPending
			if s.Config.RefusedStamp && fields["record_seal_refused_at"] == nil {
				return tx.Update(ref, row{"record_seal_refused_at": now})
			}
		case !truthy(fields[partialField]):
			return s.commitSeal(tx, ref, uid, cid, fields, version, now, &observation)
		}
		return nil
	})
	if err != nil {
		return Sealed, err
	}
	if observation != nil {
		s.observeLedger(ctx, *observation)
		if s.Config.ObserveSeal != nil {
			s.Config.ObserveSeal(ctx, *observation)
		}
	}
	return outcome, nil
}

func (s Store) commitSeal(tx *docstore.Tx, ref docstore.Ref, uid, cid string, fields row, version int64, now float64, observation **Observation) error {
	wake, wakeJob, err := s.prepareWake(tx, uid, cid, fields, now)
	if err != nil {
		return err
	}
	if !truthy(fields[closedField]) || fields["record_seal_refused_at"] != nil {
		patch := row{closedField: true}
		if !truthy(fields[closedField]) {
			patch["record_sealed_at"] = now
		}
		if fields["record_seal_refused_at"] != nil {
			patch["record_seal_refused_at"] = nil
		}
		if fields["record_admitted_at"] == nil {
			patch["record_admitted_at"] = now
			*observation = &Observation{UID: uid, CID: cid, Outcome: Sealed, Revision: max(1, version), At: now}
		}
		if err := tx.Update(ref, patch); err != nil {
			return err
		}
	}
	if wakeJob {
		return tx.Update(wake, row{"available_at": 0, "record_intake_retry_at": nil})
	}
	return nil
}

func (s Store) prepareWake(tx *docstore.Tx, uid, cid string, fields row, now float64) (docstore.Ref, bool, error) {
	if !s.Config.NativeWake || !s.validStage() || fields["status"] != "completed" {
		return docstore.Ref{}, false, nil
	}
	_, segment := recordIdentity(uid, cid)
	ref, job, err := readRow(tx, s.jobs(), segment)
	if err != nil || job["state"] != "record_pending" || job["owner_id"] != uid || job["conversation_id"] != cid {
		return ref, false, err
	}
	available, hasAvailable := job["available_at"]
	if !hasAvailable {
		available = int64(0)
	}
	started, availableAt, retry := finite(job["enqueued_at"]), finite(available), finite(job["record_intake_retry_at"])
	return ref, 0 <= now-started && now-started <= 7200 && (availableAt <= now || availableAt == retry), nil
}

func finite(value any) float64 {
	switch stamp := value.(type) {
	case int64:
		return float64(stamp)
	case float64:
		if !math.IsInf(stamp, 0) {
			return stamp
		}
	}
	return math.NaN()
}
