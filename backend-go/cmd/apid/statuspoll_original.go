package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const originalOnly = "signed_rollover_original_v1"

func (p *pollReader) originalStatus(tx *docstore.Tx, row map[string]any, uid, id string) (synchttp.Status, error) {
	entries := pollValue[[]any](row["files"])
	if row["schema"] != originalOnly || row["purpose"] != originalOnly || row["settlement"] != originalOnly || row["version"] != int64(1) || row["kind"] != "record_wal_file" || row["job_id"] != id || len(entries) != 1 || !heldwire.Flag(row, "receipt") || !heldwire.Flag(row, "settled_at") {
		return synchttp.Status{}, synchttp.ErrUnavailable
	}
	entry := pollValue[map[string]any](entries[0])
	cid := pollValue[string](row["conversation_id"])
	generation, ok := row["privacy_generation"].(int64)
	if !ok || cid == "" || entry == nil {
		return synchttp.Status{}, synchttp.ErrUnavailable
	}
	wire := make(map[string]any, len(entry))
	for k, v := range entry {
		if f, isFloat := v.(float64); isFloat {
			v = apix.Float(f)
		}
		wire[k] = v
	}
	identity, err := heldwire.IdentityJSON([]any{originalOnly, uid, cid, generation, wire})
	key := fmt.Sprintf("%x", sha256.Sum256(identity))
	if err != nil || row["file_id"] != key || id != "bp_wh_"+key {
		return synchttp.Status{}, synchttp.ErrUnavailable
	}
	user, err := heldwire.User(tx, uid, generation)
	if err != nil {
		return synchttp.Status{}, err
	}
	first, err := originalRecording(tx, uid, pollValue[string](row["first_conversation_id"]), row, user)
	if err != nil {
		return synchttp.Status{}, err
	}
	target, err := originalRecording(tx, uid, cid, row, user)
	if err != nil {
		return synchttp.Status{}, err
	}
	if !originalInterval(first, target, entry) || !originalBinding(target, row, id) {
		return synchttp.Status{}, synchttp.ErrUnavailable
	}
	if err = originalVisible(tx, uid, cid, id, target, row, user); err != nil {
		return synchttp.Status{}, err
	}
	p.original = row
	return synchttp.Status{JobID: id, State: "completed", Files: 1, Lane: "backfill", Reason: "original_stored", Poll: new(0), Result: &synchttp.Result{}}, nil
}

func originalRecording(tx *docstore.Tx, uid, cid string, row, user map[string]any) (map[string]any, error) {
	if cid == "" || len(cid) > 256 {
		return nil, synchttp.ErrUnavailable
	}
	deleted, err := heldwire.Doc(tx, "users", uid, "deleted_conversations", cid)
	if err != nil {
		return nil, err
	}
	if deleted != nil {
		return nil, synchttp.ErrPrivacyBlocked
	}
	recording, err := heldwire.Doc(tx, "users", uid, "conversations", cid)
	if err != nil {
		return nil, err
	}
	if heldwire.Flag(recording, "deleted") {
		return nil, synchttp.ErrPrivacyBlocked
	}
	if err = heldwire.RecordingPolicy(user, recording, true); err != nil {
		return nil, err
	}
	level, exists := user["data_protection_level"]
	if !exists {
		level = "enhanced"
	}
	if recording["record_lane_owner"] != "batch_live_v1" || recording["source"] != pollValue[string](row["source"]) || recording["client_device_id"] != pollValue[string](row["client_device_id"]) || level != row["data_protection_level"] || originalBlocked(recording) {
		return nil, synchttp.ErrUnavailable
	}
	return recording, nil
}

func originalBlocked(row map[string]any) bool {
	if row["pre_pairing_quarantined"] == true || row["home_hidden_reason"] == "pre_account_untrusted_capture" || row["status"] == "failed" || row["status"] == "merging" {
		return true
	}
	for _, k := range []string{"merge_job_id", "deleted", "deleted_spans", "v3_backfill_deleted_copies", "is_locked", "discarded", "v3_audio_purge_pending", "record_audio_removal_pending", "v3_claims_transferred_to", "sync_merged_into", "dream_duplicate_of"} {
		if heldwire.Flag(row, k) {
			return true
		}
	}
	decision := pollValue[map[string]any](row["relevance_decision"])
	if row["status"] != "completed" || decision["verdict"] != "discard" || decision["decided_by"] != "rule" {
		return false
	}
	for _, k := range []string{"sync_relevance_user_kept", "has_photos", "photos", "user_title", "starred", "folder_user_set"} {
		if heldwire.Flag(row, k) {
			return false
		}
	}
	return slices.Contains([]string{"no_content_words", "filler_only", "mic_check", "empty_transcript"}, pollValue[string](decision["reason"]))
}

func originalInterval(first, target, entry map[string]any) bool {
	stamp := func(v any) float64 {
		t := pollValue[time.Time](v)
		return float64(t.Unix()) + float64(t.Nanosecond())/1e9
	}
	firstStart, firstEnd := stamp(first["started_at"]), stamp(first["finished_at"])
	start, end := stamp(target["started_at"]), stamp(target["finished_at"])
	name := pollValue[string](entry["name"])
	tail := name[strings.LastIndexAny(name, "/_")+1:]
	if i := strings.LastIndexByte(tail, '.'); i >= 0 {
		tail = tail[:i]
	}
	capture, err := strconv.ParseFloat(tail, 64)
	if capture > 1e10 {
		capture /= 1000
	}
	if err != nil || entry["capture_start"] != capture && (capture != float64(int64(capture)) || entry["capture_start"] != int64(capture)) {
		return false
	}
	samples := pollValue[int64](entry["sample_count"])
	finish := capture + float64(samples)/16000
	return entry["sample_rate"] == int64(16000) && samples > 0 && firstStart > 0 && firstStart <= firstEnd && firstEnd <= start && start <= capture && firstEnd+60 < capture && capture < finish && finish <= end
}

func originalBinding(target, row map[string]any, id string) bool {
	binding := pollValue[map[string]any](target["external_data"])
	n := pollValue[int64](target["record_wal_original_v1"])
	return binding["recording_session_id"] == pollValue[string](row["recording_session_id"]) && binding["recording_origin_id"] == pollValue[string](row["recording_origin_id"]) && target["record_upload_revision"] == pollValue[int64](row["upload_revision"]) && originalListed(target["record_wal_original_ids_v1"], n, id)
}

func originalListed(v any, n int64, id string) bool {
	ids := pollValue[[]any](v)
	if n > 128 || int64(len(ids)) > n {
		return false
	}
	seen := map[string]bool{}
	for _, item := range ids {
		key := pollValue[string](item)
		digest, ok := strings.CutPrefix(key, "bp_wh_")
		if !ok || !pollDigest(digest) || seen[key] {
			return false
		}
		seen[key] = true
	}
	return seen[id]
}

func originalVisible(tx *docstore.Tx, uid, cid, id string, target, row, user map[string]any) error {
	card := pollValue[string](row["original_card_id"])
	if !heldwire.Flag(target, "recording") {
		if card == "" || target["id"] != card || heldwire.Flag(target, "home_hidden") || heldwire.Flag(target, "v3_derived") || heldwire.Flag(target, "claims") {
			return synchttp.ErrUnavailable
		}
		return nil
	}
	claims := pollValue[[]any](target["claims"])
	if card == "" || card == cid || len(claims) == 0 {
		return synchttp.ErrUnavailable
	}
	for _, claim := range claims {
		if pollValue[map[string]any](claim)["conversation_id"] != card {
			return synchttp.ErrUnavailable
		}
	}
	deleted, err := heldwire.Deleted(tx, uid, card, user)
	if err != nil {
		return err
	}
	if deleted {
		return synchttp.ErrPrivacyBlocked
	}
	view, err := heldwire.Doc(tx, "users", uid, "conversations", card)
	if err != nil {
		return err
	}
	if originalBlocked(view) || view["id"] != card || heldwire.Flag(view, "recording") || heldwire.Flag(view, "home_hidden") || view["v3_derived"] != true || view["status"] != "completed" || !slices.Contains(pollValue[[]any](view["v3_recording_ids"]), any(cid)) || !originalListed(view["record_wal_projected_original_ids_v1"], 128, id) {
		return synchttp.ErrUnavailable
	}
	for _, piece := range pollValue[[]any](view["recording_pieces"]) {
		if pollValue[map[string]any](piece)["recording_id"] == cid {
			return nil
		}
	}
	return synchttp.ErrUnavailable
}

// The first snapshot must be released during object IO. Recheck all authority
// documents and the exact receipt in a new snapshot before acknowledging.
func (p *pollReader) verifyOriginal(ctx context.Context, c apix.Call, id string) error {
	if p.verify == nil || p.verify(ctx, p.original) != nil {
		return synchttp.ErrUnavailable
	}
	next := *p
	next.original = nil
	uid := c.Tenant()
	return p.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		if _, err := next.durable(tx, uid, id); err != nil {
			return err
		}
		a, err := json.Marshal(p.original)
		if err != nil {
			return err
		}
		b, err := json.Marshal(next.original)
		if err != nil || !bytes.Equal(a, b) {
			return synchttp.ErrUnavailable
		}
		return nil
	})
}
