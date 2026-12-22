package pushdrecord

import (
	"context"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Seal closes a drained batch record or returns the persisted refusal.
func (s Store) Seal(ctx context.Context, uid, cid string) (SealOutcome, error) {
	return s.seal(ctx, uid, cid, "")
}

// ClearAndSeal releases the drained producer in the same fresh transaction as
// the seal decision. Ledger observation remains independent of this commit.
func (s Store) ClearAndSeal(ctx context.Context, uid, cid, token string) (SealOutcome, error) {
	if err := s.tokenValid(token); err != nil {
		return Sealed, err
	}
	return s.seal(ctx, uid, cid, token)
}

func (s Store) seal(ctx context.Context, uid, cid, token string) (SealOutcome, error) {
	var outcome SealOutcome
	var observation *Observation
	err := s.transaction(ctx, uid, cid, func(tx *docstore.Tx, ref docstore.Ref, fields row, version int64) error {
		outcome, observation = Sealed, nil
		patch := row{}
		if err := s.clearDrained(fields, patch, token); err != nil {
			return err
		}
		now := epoch(s.Clock.Now())
		switch {
		case fields == nil:
			outcome = Deleted
		case !mayRegister(fields) || fields["record_lane_owner"] == nil:
			outcome = NotBatchOwner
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
				patch["record_seal_refused_at"] = now
			}
		case !truthy(fields[partialField]):
			return s.commitSeal(tx, ref, uid, cid, fields, patch, version, now, &observation)
		}
		if len(patch) != 0 {
			return tx.Update(ref, patch)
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

func (s Store) commitSeal(tx *docstore.Tx, ref docstore.Ref, uid, cid string, fields, patch row, version int64, now float64, observation **Observation) error {
	wake, wakeJob, err := s.prepareWake(tx, uid, cid, fields, now)
	if err != nil {
		return err
	}
	if !truthy(fields[closedField]) || fields["record_seal_refused_at"] != nil {
		patch[closedField] = true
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
	}
	if len(patch) != 0 {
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

func (s Store) clearDrained(fields, patch row, token string) error {
	if token == "" || fields == nil {
		return nil
	}
	sessions, err := uploadSessions(fields)
	if err != nil {
		return err
	}
	value, present := sessions[token]
	if !present {
		// A lost response can replay a closed row. A missing token
		// cannot authorize sealing a different open revision.
		if len(sessions) == 0 && !truthy(fields[closedField]) && !truthy(fields[partialField]) &&
			!truthy(fields["record_upload_failed"]) && mayRegister(fields) && fields["record_lane_owner"] != nil {
			return ErrToken
		}
		return nil
	}
	producer, owned := s.owned(value)
	if _, stopped := producer["abandoned_at"]; !owned || stopped {
		return ErrToken
	}
	delete(sessions, token)
	updateSessions(fields, patch, sessions)
	return nil
}
