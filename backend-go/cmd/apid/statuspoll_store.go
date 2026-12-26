package main

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

type pollReader struct {
	receipt     bool
	groupLedger map[string]any
	member      map[string]any
	original    map[string]any
	verify      func(context.Context, map[string]any) error
	synchttp.SyncProcessor
	skipPercent            int
	frames                 func(context.Context, apix.Call) bool
	frameRow               map[string]any
	frameJobs              []map[string]any
	docs                   *docstore.Store
	redis                  *redisx.Client
	stage, fence           string
	memberSession, backlog string
	release                func(context.Context, apix.Call, string) int
	retired                bool
}

func (p *pollReader) collection(name string) string {
	if p.stage == "prod" {
		return name
	}
	return name + "_" + p.stage
}

func (p *pollReader) Lookup(ctx context.Context, c apix.Call, id string, repair bool) (synchttp.Status, bool, error) {
	snapshot := *p
	if synchttp.SessionHandle(id) {
		return p.SyncProcessor.Lookup(ctx, c, id, repair)
	}
	if !strings.HasPrefix(id, "bp_") {
		return p.legacy(ctx, c, id)
	}
	view := strings.HasPrefix(id, "bp_go_")
	var status synchttp.Status
	uid := c.Tenant()
	err := p.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		var err error
		snapshot = *p
		if view {
			status, err = p.view(tx, uid, id)
		} else {
			status, err = snapshot.durable(tx, uid, id)
		}
		return err
	})
	if err == nil && snapshot.original != nil {
		err = snapshot.verifyOriginal(ctx, c, id)
	}
	if errors.Is(err, docstore.ErrOwnerDeleting) {
		err = synchttp.ErrPrivacyBlocked
	}
	if err == nil {
		status = snapshot.groupStatus(ctx, c, status)
		snapshot.attachFrames(ctx, c, view, status.Result)
	}
	return status, status.JobID == id, err
}

// A Go group is read after releasing the Firestore snapshot. An unavailable
// target leaves the original member queued, preserving the phone's copy.
func (p *pollReader) groupStatus(ctx context.Context, c apix.Call, member synchttp.Status) synchttp.Status {
	if p.backlog != "" && p.release != nil {
		if ms := p.release(ctx, c, p.backlog); ms > 0 {
			member.Poll = &ms
		}
	}
	if p.memberSession != "" && p.SyncProcessor != nil {
		if group, found, err := p.SyncProcessor.Lookup(ctx, c, p.memberSession, false); err == nil && found {
			group.JobID = member.JobID
			group.SpeechSeconds = nil
			return group
		}
	}
	return member
}

func (p *pollReader) legacy(ctx context.Context, c apix.Call, id string) (synchttp.Status, bool, error) {
	prefix := ""
	if p.stage != "prod" {
		prefix = p.stage + ":"
	}
	raw, _, err := p.redis.Get(ctx, prefix+"sync_job:"+id)
	if err != nil {
		return synchttp.Status{}, false, err
	}
	var job map[string]any
	if json.Unmarshal([]byte(raw), &job) != nil || len(job) == 0 {
		return p.archive(ctx, c, id)
	}
	if err := legacyIdentity(job, c.Tenant(), id); err != nil {
		return synchttp.Status{}, false, err
	}
	if needsFinalizer(job, p.fence, float64(time.Now().UnixMilli())/1000) {
		if job["status"] == "processing" || job["status"] == "queued" {
			// Python returns its initial snapshot when SET NX loses to a live worker.
			_, held, lockErr := p.redis.Get(ctx, prefix+"sync_job_lock:"+id)
			if lockErr == nil && held {
				return projectLegacy(job, id)
			}
		}
		return synchttp.Status{}, false, synchttp.ErrUnavailable
	}
	// Python's compare-and-delete is a no-op unless this job owns the slot.
	if job["lane"] == "backfill" && (job["status"] == "failed" || job["status"] == "partial_failure") {
		slot, _, slotErr := p.redis.Get(ctx, prefix+"sync_backfill:inflight:"+c.Tenant())
		if slotErr != nil || slot == id {
			return synchttp.Status{}, false, synchttp.ErrUnavailable
		}
	}
	return projectLegacy(job, id)
}

func legacyIdentity(job map[string]any, uid, id string) error {
	if _, ok := job["uid"]; !ok {
		return synchttp.ErrInvalidStatus
	}
	if job["uid"] != uid {
		return synchttp.ErrWrongOwner
	}
	if _, ok := job["job_id"].(string); !ok {
		return synchttp.ErrInvalidStatus
	}
	if job["job_id"] != id {
		return synchttp.ErrUnavailable
	}
	return nil
}

func projectLegacy(job map[string]any, id string) (synchttp.Status, bool, error) {
	// _read_sync_job_status selects only terminal errors and results.
	delete(job, "poll_after_ms")
	delete(job, "total_files")
	terminal := job["status"] == "completed" || job["status"] == "failed" || job["status"] == "partial_failure"
	for _, key := range []string{"error", "result"} {
		if !terminal || !pollTruthy(job[key]) {
			delete(job, key)
		}
	}
	status, err := pollProjection(job, id)
	return status, err == nil, err
}

func normalizePollResult(result map[string]any) bool {
	for _, k := range []string{"new_memories", "updated_memories", "errors", "failed_segments", "total_segments"} {
		if v, set := result[k]; set && v == nil {
			return false
		}
	}
	for _, k := range []string{"failed_segments", "total_segments"} {
		if v, set := result[k]; set {
			result[k] = pollCount(v)
		}
	}
	for _, k := range []string{"held_audio", "speech_detected_no_text"} {
		if v := result[k]; v != nil {
			value, issues := apix.QueryBool(apix.Input{Query: func(string) []string { return []string{fmt.Sprint(v)} }}, k)
			if issues != nil {
				return false
			}
			result[k] = value
		}
	}
	return true
}

func pollCount(v any) any {
	switch x := v.(type) {
	case bool:
		if x {
			return 1
		}
		return 0
	case string:
		if n, issues := apix.QueryInt(apix.Input{Query: func(string) []string { return []string{x} }}, ""); issues == nil {
			return n
		}
	}
	return v
}

// Recoveries require the run lease and a writable ledger. Never publish a
// terminal response from a read-only poll while cleanup is outstanding.
func needsFinalizer(job map[string]any, mode string, now float64) bool {
	active := job["ledger_fence_mode"] == "active"
	if job["status"] == "failed" || job["status"] == "partial_failure" {
		_, content := job["content_id"].(string)
		return active && content
	}
	if job["dispatch_mode"] != "cloud_tasks" || (mode != "" && mode != "active" && mode != "legacy") || active && mode != "active" {
		return false
	}
	deferred, has := job["deferred_until"].(float64)
	if deferred > now {
		return false
	}
	threshold := 600.0
	switch job["status"] {
	case "queued":
		if !has {
			if job["started_at"] != nil || job["attempt"] != nil {
				return false
			}
			threshold = 1800
		}
	case "processing":
	default:
		return false
	}
	updated, ok := job["updated_at"].(float64)
	if !ok || updated == 0 {
		updated, ok = job["created_at"].(float64)
	}
	return ok && now-updated > threshold
}

func pollDoc(tx *docstore.Tx, collection, key string, more ...string) (map[string]any, error) {
	ref, err := docstore.Doc(collection, key, more...)
	if err != nil {
		return nil, err
	}
	var doc map[string]any
	_, err = tx.Get(ref, &doc)
	return doc, err
}

func pollAuthority(tx *docstore.Tx, uid string) (map[string]any, error) {
	return pollDoc(tx, "batch_pipeline_privacy", fmt.Sprintf("%x", sha256.Sum256([]byte(uid))))
}

func (p *pollReader) archive(ctx context.Context, c apix.Call, id string) (synchttp.Status, bool, error) {
	if !p.retired || utf8.RuneCountInString(id) > 128 || strings.TrimSpace(id) != id {
		return synchttp.Status{}, false, nil
	}
	uid := c.Tenant()
	found := false
	err := p.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		row, err := pollDoc(tx, p.collection("sync_retired_handles"), id)
		if err != nil {
			return err
		}
		content := pollValue[string](row["content_id"])
		if row["uid"] != uid || row["job_id"] != id || content == "" || utf8.RuneCountInString(content) > 256 || strings.TrimSpace(content) != content || strings.Contains(content, "/") {
			return nil
		}
		owner, err := pollDoc(tx, p.collection("sync_retired_handle_owners"), uid)
		if err != nil || owner["enabled"] != true {
			return err
		}
		_, err = pollUser(tx, uid, nil)
		found = err == nil
		return err
	})
	// Python treats an unavailable archive as an unknown legacy handle.
	if found && err == nil {
		return synchttp.Status{JobID: id, State: "completed", Lane: "backfill", Reason: "sync_retired_preserved", Result: &synchttp.Result{}}, true, nil
	}

	return synchttp.Status{}, false, nil
}

func pollProjection(row map[string]any, id string) (synchttp.Status, error) {
	if _, ok := row["status"].(string); !ok {
		return synchttp.Status{}, synchttp.ErrInvalidStatus
	}
	fields := map[string]any{"job_id": id, "status": row["status"]}
	for _, key := range []string{"total_files", "total_segments", "processed_segments", "successful_segments", "failed_segments", "lane"} {
		if v, ok := row[key]; ok && v == nil {
			return synchttp.Status{}, synchttp.ErrInvalidStatus
		}
	}
	for _, key := range []string{"lane", "error", "reason_code"} {
		if row[key] != nil {
			fields[key] = row[key]
		}
	}
	for _, key := range []string{"total_files", "total_segments", "processed_segments", "successful_segments", "failed_segments", "poll_after_ms", "retry_after", "recording_age_seconds"} {
		if row[key] != nil {
			fields[key] = pollCount(row[key])
		}
	}
	if row["result"] != nil {
		result, ok := row["result"].(map[string]any)
		if !ok || !normalizePollResult(result) {
			return synchttp.Status{}, synchttp.ErrInvalidStatus
		}
		fields["result"] = result
	}
	status := synchttp.Status{Lane: "fresh", EmptyReason: row["reason_code"] == "", EmptyError: row["error"] == ""}
	raw, err := json.Marshal(fields)
	if err != nil || json.Unmarshal(raw, &status) != nil {
		return synchttp.Status{}, synchttp.ErrInvalidStatus
	}
	return status, nil
}

func (p *pollReader) view(tx *docstore.Tx, uid, id string) (synchttp.Status, error) {
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return synchttp.Status{}, err
	}
	rows, err := tx.ScanChildren(user, docstore.GroupScan{Collection: p.collection("sync_content_ledger"), Limit: 2, FullDocument: true,
		Filters: []docstore.Filter{{Field: "job_id", Operator: "==", Value: id}}})
	if err != nil || len(rows) != 1 {
		return synchttp.Status{}, err
	}
	row := rows[0].Fields
	epoch := pollValue[int64](row["engine_epoch"])
	if epoch < 1 || row["engine"] != "go" || row["job_id"] != id {
		return synchttp.Status{}, nil
	}
	goRow := pollValue[map[string]any](row["batch_go"])
	view := pollValue[map[string]any](goRow["status"])
	cancelled := row["status"] == "owner_cancelled"
	if !cancelled {
		if err = checkPollView(tx, uid, row, goRow, view); err != nil {
			return synchttp.Status{}, err
		}
	}
	if !pollTruthy(view["status"]) {
		return synchttp.Status{}, synchttp.ErrUnavailable
	}
	if cancelled {
		if view["total_segments"] == nil {
			return synchttp.Status{}, synchttp.ErrInvalidStatus
		}
		view["status"], view["reason_code"], view["result"], view["poll_after_ms"] = "failed", "owner_cancelled", nil, 0
		view["processed_segments"], view["successful_segments"], view["failed_segments"] = 0, 0, view["total_segments"]
		delete(view, "retry_after")
	} else if raw := view["retry_at"]; raw != nil {
		retry, ok := pollRetry(raw)
		if !ok {
			return synchttp.Status{}, synchttp.ErrInvalidStatus
		}
		now := time.Now().Unix()
		view["retry_after"] = max(now, retry) - now
	}
	return pollProjection(view, id)
}

func pollRetry(raw any) (int64, bool) {
	switch v := raw.(type) {
	case int64:
		return v, true
	case float64:
		return int64(v), true
	case bool:
		if v {
			return 1, true
		}
		return 0, true
	case string:
		n, err := strconv.ParseInt(strings.TrimSpace(v), 10, 64)
		return n, err == nil
	default:
		return 0, false
	}
}

func checkPollView(tx *docstore.Tx, uid string, row, goRow, view map[string]any) error {
	if pollFlag(goRow, "privacy_blocked") || pollFlag(view, "privacy_blocked") {
		return synchttp.ErrPrivacyBlocked
	}
	auth, err := pollAuthority(tx, uid)
	if err != nil {
		return err
	}
	global, err := pollDoc(tx, "batch_pipeline_privacy_global", "epoch")
	if err != nil {
		return err
	}
	token := pollValue[string](auth["memo_token"])
	_, decodeErr := hex.DecodeString(token)
	memo, hasMemo := auth["memo_blocked"]
	generation, ok := auth["generation"].(int64)
	if !ok || generation != row["privacy_generation"] || auth["memo_schema"] != int64(1) || len(token) != 32 || decodeErr != nil ||
		auth["blocked"] != false || auth["purging"] != false || hasMemo && memo != false || global["frozen"] != false {
		return synchttp.ErrPrivacyBlocked
	}
	subjects, ok := goRow["status_subjects"].([]any)
	if !ok && goRow["status_subjects"] != nil {
		return synchttp.ErrUnavailable
	}
	for _, v := range subjects {
		cid := pollValue[string](v)
		deleted, err := pollDoc(tx, "users", uid, "deleted_conversations", cid)
		if err != nil {
			return err
		}
		if deleted != nil {
			return synchttp.ErrPrivacyBlocked
		}
	}
	return nil
}

func pollValue[T any](v any) T {
	if value, ok := v.(T); ok {
		return value
	}
	var zero T
	return zero
}

func (p *pollReader) skipSources(uid string) bool {
	if p.skipPercent == 100 {
		return true
	}
	hash := sha256.Sum256([]byte("bpp_status_skip:" + uid))
	return int(binary.BigEndian.Uint64(hash[:8])%100) < p.skipPercent
}
