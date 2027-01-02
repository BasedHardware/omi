package pushdrecord

import (
	"context"
	"crypto/rand"
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Projection identifies the first publication for a specific seal.
type Projection struct {
	Ready    bool
	SealedAt float64
}

func eligible(fields row) bool {
	return fields != nil && !truthy(fields["discarded"]) && fields["private_cloud_sync_enabled"] != false
}

func publishedAudio(fields row, uid, cid string) bool {
	files, ok := fields["audio_files"].([]any)
	if !ok {
		return false
	}
	for _, item := range files {
		file, valid := item.(map[string]any)
		if valid && file["uid"] == uid && file["conversation_id"] == cid && truthy(file["id"]) {
			return true
		}
	}
	return false
}

// WaitForProjection follows the close retry schedule in pusher_playback_coordinator.py.
// A reopened recording, another seal or a deletion ends the observation.
func (s Store) WaitForProjection(ctx context.Context, uid, cid string, sealedAt float64) (bool, error) {
	for _, delay := range []time.Duration{15 * time.Second, time.Minute, 3 * time.Minute} {
		select {
		case <-ctx.Done():
			return false, ctx.Err()
		case <-s.Clock.After(delay):
		}
		var ready, stop bool
		call, cancel := context.WithTimeout(ctx, 10*time.Second)
		err := s.transaction(call, uid, cid, func(_ *docstore.Tx, _ docstore.Ref, fields row, _ int64) error {
			stop = !eligible(fields) || !truthy(fields[closedField]) || timestamp(fields["record_sealed_at"]) != sealedAt ||
				truthy(fields[sessionsField]) || truthy(fields[partialField]) || truthy(fields["record_upload_failed"]) || !mayRegister(fields) || fields["record_lane_owner"] == nil
			ready = !stop && publishedAudio(fields, uid, cid)
			return nil
		})
		cancel()
		if err != nil {
			return false, err
		}
		if stop || ready {
			return ready, nil
		}
	}
	return false, nil
}

// Seal closes a drained batch record or returns the persisted refusal. The second
// result reports a published projection observed on the transition to closed.
func (s Store) Seal(ctx context.Context, uid, cid string) (SealOutcome, Projection, error) {
	var outcome SealOutcome
	var observation *Observation
	var projection Projection
	err := s.transaction(ctx, uid, cid, func(tx *docstore.Tx, ref docstore.Ref, fields row, version int64) error {
		outcome, observation, projection = Sealed, nil, Projection{}
		now := epoch(s.Clock.Now())
		switch {
		case fields == nil:
			outcome = Deleted
		case !mayRegister(fields) || fields["record_lane_owner"] == nil:
			outcome = NotBatchOwner
		case fields["record_seal_engine"] == "python":
			outcome = NotBatchOwner
		case s.Config.Held.contains(uid, cid):
			outcome = RepairHold
		case s.Config.WorkerSeal && s.Config.RecordingShadow && fields["record_seal_engine"] == "go":
			outcome = ProducerPending
			return s.observeState(tx, uid, cid, "open")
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
				return updateRecording(tx, ref, uid, cid, row{"record_seal_refused_at": now})
			}
		case !truthy(fields[partialField]):
			if eligible(fields) && !truthy(fields[closedField]) {
				projection = Projection{Ready: publishedAudio(fields, uid, cid), SealedAt: now}
			}
			return s.commitSeal(tx, ref, uid, cid, fields, version, now, &observation)
		}
		return nil
	})
	if err != nil {
		return Sealed, Projection{}, err
	}
	if observation != nil {
		s.observeLedger(ctx, *observation)
		if s.Config.ObserveSeal != nil {
			s.Config.ObserveSeal(ctx, *observation)
		}
	}
	return outcome, projection, nil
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
			if err := s.observeSeal(tx, uid, cid); err != nil {
				return err
			}
		}
		if fields["record_seal_refused_at"] != nil {
			patch["record_seal_refused_at"] = nil
		}
		if fields["record_admitted_at"] == nil {
			patch["record_admitted_at"] = now
			*observation = &Observation{UID: uid, CID: cid, Outcome: Sealed, Revision: max(1, version), At: now}
		}
		if err := updateRecording(tx, ref, uid, cid, patch); err != nil {
			return err
		}
	}
	if wakeJob {
		return tx.Update(wake, row{"available_at": 0, "record_intake_retry_at": nil})
	}
	return nil
}

func (s Store) observeSeal(tx *docstore.Tx, uid, cid string) error {
	return s.observeState(tx, uid, cid, "sealed")
}

// observeOpen queues the seal workerd owes. Published words outrank any "open"
// (recording/rules.Next), so a row that may have them reports them again under Go.
// Python's recording_facts.reopened follows the same rule.
func (s Store) observeOpen(tx *docstore.Tx, uid, cid string, fields row) error {
	for _, key := range []string{closedField, "transcript_segments", "transcript_parts_present"} {
		if truthy(fields[key]) {
			return s.observeState(tx, uid, cid, "words_saved")
		}
	}
	return s.observeState(tx, uid, cid, "open")
}

func (s Store) observeState(tx *docstore.Tx, uid, cid, state string) error {
	if !s.Config.RecordingShadow {
		return nil
	}
	fact, err := docstore.Doc("users", uid, "recording_facts", rand.Text())
	if err != nil {
		return err
	}
	return tx.Create(fact, row{"conversation_id": cid, "state": state, "engine": "go", "expires_at": s.Clock.Now().Add(7 * 24 * time.Hour)})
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
