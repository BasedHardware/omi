package main

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func pollDigest(value string) bool {
	if len(value) != 64 || strings.ToLower(value) != value {
		return false
	}
	_, err := hex.DecodeString(value)
	return err == nil
}

// An existing duplicate witness is authoritative even when it has expired.
// Never fall through to a different intake with the same canonical handle.
func pollWitness(tx *docstore.Tx, uid, id string, w map[string]any) (synchttp.Status, error) {
	cid := pollValue[string](w["conversation_id"])
	generation, ok := w["privacy_generation"].(int64)
	key := fmt.Sprintf("bp_%x", sha256.Sum256([]byte("record-v1:"+uid+":"+cid)))
	if w["owner_id"] != uid || cid == "" || strings.Contains(cid, "/") || !ok || key != id {
		return synchttp.Status{}, nil
	}
	user, err := heldwire.User(tx, uid, generation)
	if err != nil {
		return synchttp.Status{}, err
	}
	deleted, err := heldwire.Deleted(tx, uid, cid, user)
	if err != nil {
		return synchttp.Status{}, err
	}
	if deleted {
		return synchttp.Status{}, synchttp.ErrPrivacyBlocked
	}
	row, err := heldwire.Doc(tx, "users", uid, "conversations", cid)
	if err != nil || !witnessRecord(row) {
		return synchttp.Status{}, err
	}
	if heldwire.Flag(row, "deleted") || heldwire.Flag(row, "sync_merged_into") {
		retained, e := retainedWitness(tx, uid, cid, row)
		if e != nil || !retained {
			return synchttp.Status{}, e
		}
	}
	return witnessReply(id, user, row, w)
}

func witnessRecord(row map[string]any) bool {
	if row["wal_duplicate_settled_v1"] != true || row["record_lane_owner"] != "batch_live_v1" || row["record_audio_closed"] != true {
		return false
	}
	if row["status"] != "completed" && (row["status"] != "merging" || !heldwire.Flag(row, "merge_job_id")) {
		return false
	}
	for _, key := range []string{"record_audio_partial", "record_upload_failed", "record_upload_sessions", "record_wal_handoff_present", "record_wal_original_v1"} {
		if heldwire.Flag(row, key) {
			return false
		}
	}
	return !heldwire.Flag(row, "record_audio_removal_pending") || heldwire.Flag(row, "wal_duplicate_merge_target_v1")
}

func retainedWitness(tx *docstore.Tx, uid, cid string, row map[string]any) (bool, error) {
	target := pollValue[string](row["wal_duplicate_merge_target_v1"])
	if target == "" || row["deleted"] != true || row["sync_merged_into"] != target {
		return false, nil
	}
	next, err := heldwire.Doc(tx, "users", uid, "conversations", target)
	return next["private_cloud_sync_enabled"] == true && !heldwire.Flag(next, "uses_custom_stt") && !heldwire.Flag(next, "deleted") && !heldwire.Flag(next, "sync_merged_into") && slices.Contains(pollValue[[]any](next["wal_duplicate_retained_donors_v1"]), any(cid)), err
}

func witnessReply(id string, user, row, w map[string]any) (synchttp.Status, error) {
	expiry := pollValue[time.Time](w["expires_at"])
	finished := pollValue[time.Time](row["finished_at"]).UTC()
	reply := pollValue[map[string]any](w["reply"])
	if finished.IsZero() || !expiry.After(time.Now()) || w["kind"] != "wal_duplicate_terminal_v1" || !pollDigest(pollValue[string](w["scope"])) || reply["job_id"] != id || reply["status"] != "completed" {
		return synchttp.Status{}, nil
	}
	format := "2006-01-02T15:04:05"
	if finished.Nanosecond() >= 1000 {
		format += ".000000"
	}
	level := pollValue[string](user["data_protection_level"])
	if level == "" {
		level = "enhanced"
	}
	external := pollValue[map[string]any](row["external_data"])
	binding, err := synchttp.WALBinding([]any{row["record_upload_revision"], finished.Format(format + "-07:00"), row["source"], row["client_device_id"], external["recording_session_id"], level})
	if err != nil || w["binding"] != binding {
		return synchttp.Status{}, err
	}
	return pollProjection(reply, id)
}
