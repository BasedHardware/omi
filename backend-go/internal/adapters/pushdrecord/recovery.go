package pushdrecord

import (
	"maps"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func recordIdentity(uid, cid string) (content, segment string) {
	content = digest("record-v1:" + uid + ":" + cid)
	return content, digest(content + ":0")
}

func (s Store) validStage() bool {
	switch s.Config.Stage {
	case "prod", "dev", "local", "offline":
		return true
	default:
		return false
	}
}

func (s Store) jobs() string { return "batch_pipeline_" + s.Config.Stage + "_jobs" }

func readRow(tx *docstore.Tx, collection, id string, rest ...string) (docstore.Ref, row, error) {
	ref, err := docstore.Doc(collection, id, rest...)
	if err != nil {
		return docstore.Ref{}, nil, err
	}
	var fields row
	_, err = tx.Get(ref, &fields)
	return ref, fields, err
}

// prepareRecovery mirrors the Python late-frame coordinator. The original
// job and its completed/leased output stay immutable. Read all authorities
// before queuing the recovery write; the barrier and coordinator commit together.
func (s Store) prepareRecovery(tx *docstore.Tx, uid, cid string, fields, patch row, revision int64, now float64) (bool, error) {
	finish, finished := fields["finished_at"].(time.Time)
	if !finished {
		return false, nil
	}
	if !s.validStage() {
		return false, ErrSchema
	}
	content, segment := recordIdentity(uid, cid)
	ref, original, err := readRow(tx, s.jobs(), segment)
	if err != nil {
		return false, err
	}
	if recoveryUnneeded(original, fields, patch, revision) {
		if s.Config.Held.contains(uid, cid) {
			delete(patch, closedField)
		}
		return false, nil
	}
	originalCoordinator := truthy(original["partial_coordinator"]) || original["state"] == "partial_retired"
	job := maps.Clone(original)
	ready := true
	if !originalCoordinator {
		segment = digest("record-lease-recovery-v1:" + uid + ":" + cid)
		ref, job, err = readRow(tx, s.jobs(), segment)
		if err != nil {
			return false, err
		}
		ready, err = s.publicationReady(tx, uid, content, original)
		if err != nil {
			return false, err
		}
	}
	generation, err := recoveryGeneration(tx, uid, fields)
	if err != nil {
		return false, err
	}
	if s.Config.Held.contains(uid, cid) {
		return false, nil
	}
	if job == nil {
		job = row{}
	}
	state := "record_recovery_waiting"
	if ready {
		state = "record_pending"
	}
	policy, source, err := s.recoveryPolicy(uid, state, job, original)
	if err != nil {
		return false, err
	}
	mark, err := partialMark(fields[partialField], finish, revision, now)
	if err != nil {
		return false, err
	}
	maps.Copy(job, row{
		"segment_id": segment, "owner_id": uid, "owner_key": digest(uid), "conversation_id": cid,
		"privacy_generation": generation, "priority": 0, "state": state, "available_at": now,
		"record_content_id": content, "record_snapshot": recoverySnapshot(fields), "policy": policy,
		"policy_source": source, "merge_pending": false, "partial_coordinator": true,
		"lease_recovery": !originalCoordinator, "partial_reason": mark["reason"],
	})
	setDefault(job, "enqueued_at", now)
	if err := restartInventory(job["partial_run"], now); err != nil {
		return false, err
	}
	patch[closedField], patch[partialField] = false, mark
	return true, tx.Set(ref, job)
}

func recoveryUnneeded(original, fields, patch row, revision int64) bool {
	if truthy(original["partial_coordinator"]) || truthy(fields[partialField]) {
		return false
	}
	captured := original["record_input_upload_revision"]
	if captured != nil && revision <= int64(number(captured)) {
		return true
	}
	if (len(original) == 0 && !truthy(fields[closedField])) ||
		(original["state"] == "record_pending" && captured == nil && !truthy(original["projection_binding"])) {
		patch[closedField] = false
		return true
	}
	return false
}

func restartInventory(raw any, now float64) error {
	if !truthy(raw) {
		return nil
	}
	run, ok := raw.(map[string]any)
	if !ok {
		return ErrSchema
	}
	delete(run, "retired_at")
	if run["complete"] == false {
		// As Python's rearmed_run: a page in work goes on, or its audio would be recognized and billed twice.
		run["rescan_pending"] = true
		return nil
	}
	maps.Copy(run, row{"next_inventory_at": now, "inventory_changed_at": now, "complete": true, "fingerprint": ""})
	return nil
}

func (s Store) publicationReady(tx *docstore.Tx, uid, content string, original row) (bool, error) {
	intakes := "batch_pipeline_" + s.Config.Stage + "_intakes"
	_, intake, err := readRow(tx, intakes, "bp_"+content)
	if err != nil {
		return false, err
	}
	if intake == nil {
		return len(original) == 0 || original["state"] == "committed", nil
	}
	ledger := "sync_content_ledger"
	if s.Config.Stage != "prod" {
		ledger += "_" + s.Config.Stage
	}
	_, entry, err := readRow(tx, "users", uid, ledger, content)
	return entry["status"] == "completed", err
}

func recoveryGeneration(tx *docstore.Tx, uid string, fields row) (int64, error) {
	_, profile, err := readRow(tx, "users", uid)
	if err != nil {
		return 0, err
	}
	level, hasLevel := profile["data_protection_level"]
	enabled, hasSync := profile["private_cloud_sync_enabled"]
	liveDenied := fields["record_lane_owner"] == "batch_live_v1" &&
		(truthy(fields["uses_custom_stt"]) || !truthy(fields["private_cloud_sync_enabled"]) || (hasSync && !truthy(enabled)))
	if profile == nil || (hasLevel && level != "standard" && level != "enhanced") || profile["migration_status"] != nil || liveDenied {
		return 0, ErrRecord
	}
	_, privacy, err := readRow(tx, "batch_pipeline_privacy", digest(uid))
	if err != nil {
		return 0, err
	}
	if truthy(privacy["blocked"]) || truthy(privacy["purging"]) {
		return 0, ErrRecord
	}
	generation, ok := privacy["generation"].(int64)
	if !ok && privacy["generation"] != nil {
		return 0, ErrSchema
	}
	return generation, nil
}

func (s Store) recoveryPolicy(uid, state string, job, original row) (row, any, error) {
	source := job["policy_source"]
	if !truthy(source) {
		source = original["policy_source"]
		if _, exists := original["policy_source"]; !exists {
			source = "admission"
		}
	}
	value := job["policy"]
	if !truthy(value) {
		value = original["policy"]
	}
	if value == nil {
		// C3 must bind the same admitting policy for pre-policy reservations.
		// Guessing policy here could expose retained audio to the wrong route.
		if s.Config.RecoveryPolicy == nil {
			return nil, nil, ErrSchema
		}
		policy := s.Config.RecoveryPolicy(uid, state == "record_pending")
		if policy == nil {
			return nil, nil, ErrSchema
		}
		return policy, "fallback", nil
	}
	policy, ok := value.(map[string]any)
	if !ok {
		return nil, nil, ErrSchema
	}
	return policy, source, nil
}

func partialMark(raw any, finish time.Time, revision int64, now float64) (row, error) {
	mark := row{}
	if truthy(raw) {
		var ok bool
		mark, ok = raw.(map[string]any)
		if !ok {
			return nil, ErrSchema
		}
	}
	maps.Copy(mark, row{"version": 1, "finished_at": finish, "upload_revision": revision})
	setDefault(mark, "reason", "tail_lost_or_unproven")
	setDefault(mark, "generation", 0)
	setDefault(mark, "applied_generation", 0)
	setDefault(mark, "finished_partial_at", time.UnixMicro(int64(now*1e6)).UTC())
	return mark, nil
}

func recoverySnapshot(fields row) row {
	snapshot := row{}
	for _, key := range []string{"id", "source", "language", "client_device_id", "client_platform", "started_at", "finished_at", "data_protection_level"} {
		snapshot[key] = fields[key]
	}
	if external, ok := fields["external_data"].(map[string]any); ok && external["server_batch_only"] == true {
		snapshot["server_batch_only"] = true
	}
	return snapshot
}

func setDefault(fields row, name string, value any) {
	if _, exists := fields[name]; !exists {
		fields[name] = value
	}
}

// registerDue uses the canonical segment identity. Never replace another job or
// manufacture a routing decision for a reservation with no admission policy.
func (s Store) registerDue(tx *docstore.Tx, uid, cid string, f row, generation int64, now float64) error {
	content, id := recordIdentity(uid, cid)
	ref, job, e := readRow(tx, s.jobs(), id)
	if e != nil {
		return e
	}
	if job != nil {
		if job["owner_id"] != uid || job["conversation_id"] != cid || job["privacy_generation"] != generation {
			return ErrRecord
		}
		if job["state"] == "record_pending" && number(job["available_at"]) <= now {
			return tx.Update(ref, row{"available_at": 0})
		}
		return nil
	}
	// The immutable live owner is the admission receipt (live.register_recording).
	// Never take policy, funding or external provider claims from the recording.
	if f["record_lane_owner"] != "batch_live_v1" || f["private_cloud_sync_enabled"] != true || truthy(f["uses_custom_stt"]) {
		return ErrRecord
	}
	policy := row{"schema_version": 1, "source_role": "admission", "batch_enabled": true, "live_admission_enabled": true, "live_record_enabled": true, "stt_route": "parakeet", "provider_reason": "none", "provider_service": "none"}
	snapshot := recoverySnapshot(f)
	snapshot["id"] = cid
	return tx.Create(ref, row{"segment_id": id, "owner_id": uid, "owner_key": digest(uid), "conversation_id": cid, "privacy_generation": generation, "priority": 0, "state": "record_pending", "available_at": now, "enqueued_at": now, "record_content_id": content, "record_snapshot": snapshot, "policy": policy, "policy_source": "admission", "merge_pending": false})
}
