package main

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (b *batch) syncPrivacy() (apix.Unit, error) {
	if b.docs == nil {
		return synchttp.PrivacyUnit(nil, nil), nil
	}
	stage, err := syncStage()
	if err != nil || b.redis == nil {
		return apix.Unit{}, errors.New("sync privacy check requires stage and Redis")
	}
	return synchttp.PrivacyUnit(b.pollCache(stage), b.mayResume), nil
}

func (b *batch) mayResume(ctx context.Context, c apix.Call, q synchttp.ResumeCheck) (bool, error) {
	uid := c.Tenant()
	var allowed bool
	err := b.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var err error
		allowed, err = resumeRecording(tx, uid, q)
		return err
	})
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		return false, synchttp.ErrPrivacyBlocked
	}
	return allowed, err
}

func resumeRecording(tx *docstore.Tx, uid string, q synchttp.ResumeCheck) (bool, error) {
	first, err := recordingBinding(tx, uid, q.Session)
	if err != nil || first == "" {
		return false, err
	}
	user, err := heldwire.User(tx, uid, nil)
	if err != nil || !resumeAccount(user, q.NoStoredReason) {
		return false, err
	}
	origin, err := resumeTarget(tx, uid, first)
	if err != nil || origin == nil {
		return false, err
	}
	initial := pollValue[map[string]any](origin["external_data"])
	if initial["recording_session_id"] != q.Session {
		return false, nil
	}
	if first == q.Conversation {
		return true, nil
	}
	target, err := resumeTarget(tx, uid, q.Conversation)
	if err != nil || target == nil {
		return false, err
	}
	current := pollValue[map[string]any](target["external_data"])
	if initial["recording_origin_id"] != q.Session || current["recording_origin_id"] != q.Session {
		return false, nil
	}
	for _, key := range []string{"source", "client_device_id"} {
		v := pollValue[string](origin[key])
		if v == "" || target[key] != v {
			return false, nil
		}
	}
	cid, err := recordingBinding(tx, uid, pollValue[string](current["recording_session_id"]))
	return cid == q.Conversation, err
}

func resumeAccount(user map[string]any, unmarked bool) bool {
	enabled, set := user["private_cloud_sync_enabled"]
	if enabled != true && (set || !unmarked) || heldwire.Truthy(user["uses_custom_stt"]) || heldwire.Truthy(user["stt_byok_enabled"]) {
		return false
	}
	if raw, exists := user["byok"]; exists {
		keys, ok := raw.(map[string]any)
		active, set := keys["active"]
		return ok && (!set || active == false)
	}
	return true
}

func recordingBinding(tx *docstore.Tx, uid, sid string) (string, error) {
	if !synchttp.RecordingKey(sid) {
		return "", nil
	}
	row, err := heldwire.Doc(tx, "users", uid, "recording_sessions", sid)
	cid := pollValue[string](row["conversation_id"])
	if err != nil || row["uid"] != uid || row["recording_session_id"] != sid || row["lifecycle_phase"] != "completed" || heldwire.Truthy(row["mapping_conflict"]) || !synchttp.RecordingKey(cid) {
		return "", err
	}
	return cid, nil
}

func resumeTarget(tx *docstore.Tx, uid, cid string) (map[string]any, error) {
	tomb, err := heldwire.Doc(tx, "users", uid, "deleted_conversations", cid)
	if err != nil || tomb != nil {
		return nil, err
	}
	row, err := heldwire.Doc(tx, "users", uid, "conversations", cid)
	if err != nil || row["id"] != cid || row["record_lane_owner"] != "batch_live_v1" || row["private_cloud_sync_enabled"] != true || row["record_audio_closed"] != true {
		return nil, err
	}
	for _, key := range []string{"uid", "owner_id"} {
		if v, set := row[key]; set && v != uid {
			return nil, synchttp.ErrPrivacyBlocked
		}
	}
	if _, set := row["retained_without_transcription_at"]; set {
		return nil, synchttp.ErrPrivacyBlocked
	}
	for _, key := range []string{"deleted", "discarded", "is_locked", "deferred", "uses_custom_stt", "sync_merged_into", "sync_merged_from",
		"record_audio_removal_pending", "merge_job_id", "wal_duplicate_merge_plan_v1", "wal_duplicate_settled_v1", "wal_duplicate_merge_target_v1", "wal_duplicate_retained_donors_v1"} {
		if heldwire.Truthy(row[key]) {
			return nil, synchttp.ErrPrivacyBlocked
		}
	}
	return row, nil
}
