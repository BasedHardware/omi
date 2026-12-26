package main

import (
	"encoding/json"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (p *pollReader) durable(tx *docstore.Tx, uid, id string) (synchttp.Status, error) {
	prefix := "batch_pipeline_" + p.stage + "_"
	if pollDigest(strings.TrimPrefix(id, "bp_")) {
		witness, err := pollDoc(tx, prefix+"intakes", "wal_duplicate_terminal_"+id)
		if err != nil {
			return synchttp.Status{}, err
		}
		if witness != nil {
			return pollWitness(tx, uid, id, witness)
		}
	}
	return p.batchStatus(tx, uid, id, false)
}

func (p *pollReader) batchStatus(tx *docstore.Tx, uid, id string, group bool) (synchttp.Status, error) {
	prefix := "batch_pipeline_" + p.stage + "_"
	row, err := pollDoc(tx, prefix+"intakes", id)
	if err != nil || len(row) == 0 {
		return synchttp.Status{}, err
	}
	if strings.HasPrefix(id, "bp_wh_") {
		return p.pollWAL(tx, row, uid, id)
	}
	member := pollTruthy(row["coalesce_group"])
	status, ids, err := intakeStatus(row, uid, id, member, p.receipt && !group)
	if err != nil || status.State == "failed" {
		return status, err
	}
	content, present := row["content_id"]
	if present && content == nil {
		content = "None"
	}
	if pollValue[string](content) == "" {
		return status, synchttp.ErrInvalidStatus
	}
	ledger, err := pollDoc(tx, "users", uid, p.collection("sync_content_ledger"), pollValue[string](content))
	if err != nil {
		return synchttp.Status{}, err
	}
	if member {
		if group {
			return status, synchttp.ErrUnavailable
		}
		return p.pollMember(tx, uid, status, row, ledger)
	}
	jobs, err := pollJobs(tx, prefix+"jobs", ids)
	if err != nil {
		return status, err
	}
	if group {
		p.groupLedger = ledger
	}
	answer, err := p.pollBatch(tx, uid, status, ledger, jobs)
	if err == nil && !group && answer.State == "completed" && answer.Reason == "" && row["frame_outcome_runs_v1"] != nil {
		p.frameRow, p.frameJobs = row, jobs
	}
	if err == nil && answer.State == "processing" && waitingOnRelease(jobs) {
		p.backlog = id
	}
	return answer, err
}

func pollJobs(tx *docstore.Tx, collection string, ids []any) ([]map[string]any, error) {
	var err error
	jobs := make([]map[string]any, len(ids))
	for i, segment := range ids {
		if segment == nil {
			// Firestore document(None) generates an unpopulated reference.
			continue
		}
		key, ok := segment.(string)
		if !ok || key == "" {
			return nil, synchttp.ErrInvalidStatus
		}
		jobs[i], err = pollDoc(tx, collection, key)
		if err != nil {
			return nil, err
		}
		if jobs[i]["audio_erased_at"] != nil {
			return nil, synchttp.ErrPrivacyBlocked
		}
	}
	return jobs, nil
}

func intakeStatus(row map[string]any, uid, id string, member, receipt bool) (synchttp.Status, []any, error) {
	if _, ok := row["owner_id"]; !ok {
		return synchttp.Status{}, nil, synchttp.ErrInvalidStatus
	}
	if row["owner_id"] != uid {
		return synchttp.Status{}, nil, synchttp.ErrWrongOwner
	}
	cancelled := row["owner_cancelled_at"] != nil

	s := synchttp.Status{JobID: id, State: "queued", Poll: new(3000)}
	if err := intakeCounts(&s, row, cancelled, member, receipt); err != nil {
		return s, nil, err
	}
	ids, ok := row["segment_ids"].([]any)
	if characters, scalar := row["segment_ids"].(string); scalar {
		for _, r := range characters {
			ids = append(ids, string(r))
		}
	} else if !ok && !member && (!cancelled || pollTruthy(row["segment_ids"])) {
		return synchttp.Status{}, nil, synchttp.ErrInvalidStatus
	}
	s.Segments = len(ids)
	if cancelled {
		s.State, s.Reason, s.Failed, s.Poll = "failed", "owner_cancelled", len(ids), new(0)
	}
	return s, ids, nil
}

func intakeCounts(s *synchttp.Status, row map[string]any, cancelled, member, receipt bool) error {
	lane, hasLane := row["lane"]
	files, hasFiles := row["total_files"]
	if cancelled {
		if !hasLane {
			lane = "fresh"
		}
		if !hasFiles {
			files = 0
		}
	} else if !hasLane || !hasFiles && !member {
		return synchttp.ErrInvalidStatus
	}
	var valid bool
	s.Lane, valid = lane.(string)
	if receipt && !member {
		// PUT projects the raw count into JSONResponse. GET validates it
		// and the lane through SyncJobStatusResponse.
		s.ReceiptFiles = &files
	} else {
		if !valid {
			return synchttp.ErrInvalidStatus
		}
		if s.Files, valid = intakeFiles(files); !valid && !member {
			return synchttp.ErrInvalidStatus
		}
	}
	return nil
}

func intakeFiles(v any) (int, bool) {
	switch n := pollCount(v).(type) {
	case int:
		return n, true
	case int64:
		return int(n), true
	case float64:
		return int(n), float64(int(n)) == n
	}
	return 0, false
}

func (p *pollReader) pollBatch(tx *docstore.Tx, uid string, s synchttp.Status, ledger map[string]any, jobs []map[string]any) (synchttp.Status, error) {
	result := pollValue[map[string]any](ledger["result"])
	completed, partial := validPollResult(result)
	completed = completed && ledger["status"] == "completed"
	counts := countPollJobs(jobs)
	var receipt synchttp.Result
	if len(result) > 0 || counts.redrive || !p.skipSources(uid) {
		raw, err := json.Marshal(result)
		if err != nil {
			return s, err
		}
		if err = json.Unmarshal(raw, &receipt); err != nil {
			return s, err
		}
		deleted, err := pollSources(tx, uid, jobs, &receipt)
		if err != nil {
			return s, err
		}
		if deleted {
			if !completed || counts.missing > 0 {
				return s, synchttp.ErrPrivacyBlocked
			}
			s.State, s.Reason, s.Poll = "completed", "conversation_deleted", new(0)
			s.Segments, s.Processed, s.Successful = receipt.Total, receipt.Total, receipt.Total
			s.Result = &synchttp.Result{Total: receipt.Total}
			return s, nil
		}
	}
	return counts.answer(s, completed, partial && ledger["status"] == "partial", receipt)
}

func (c *pollCounts) answer(s synchttp.Status, completed, partial bool, receipt synchttp.Result) (synchttp.Status, error) {
	s.Processed = c.committed
	if c.expiring > 0 || c.missing > 0 {
		s.State, s.Reason, s.Poll = "failed", "batch_artifact_missing", new(0)
		s.Successful, s.Failed = s.Processed, c.missing
		if c.expiring > 0 {
			s.Failed = c.expiring
		}
		if partial {
			s.Result = &receipt
		}
		return s, nil
	}
	if c.redrive && !completed {
		return s, synchttp.ErrUnavailable
	}
	if partial {
		s.State, s.Reason, s.Poll = "processing", "batch_unit_held", new(300000)
		s.Segments, s.Failed, s.Result = receipt.Total, receipt.Failed, &receipt
		s.Successful, s.Processed = s.Segments-s.Failed, s.Segments-s.Failed
		return s, nil
	}
	return c.project(s, completed, &receipt), nil
}

func validPollResult(result map[string]any) (bool, bool) {
	total, tok := result["total_segments"].(int64)
	failed, fok := result["failed_segments"].(int64)
	problems, eok := result["errors"].([]any)
	if !tok || !fok || !eok || len(problems) > 0 || total < 0 || result["held_audio"] == true {
		return false, false
	}
	outcome := result["outcome"]
	success := outcome == nil && total > 0 || outcome == "success" || outcome == "expected_silence"
	_, added := result["new_memories"].([]any)
	_, updated := result["updated_memories"].([]any)
	return failed == 0 && success, outcome == "partial" && added && updated && failed > 0 && failed <= total && result["held_segments"] == failed
}

type pollCounts struct {
	committed, failed, held, allowance, missing, expiring int
	redrive, active, open                                 bool
}

func countPollJobs(jobs []map[string]any) pollCounts {
	var c pollCounts
	for _, job := range jobs {
		disposition := pollValue[map[string]any](job["artifact_disposition"])
		if disposition["state"] == "missing" {
			c.missing++
		}
		c.count(job)
		for _, key := range []string{"speech_redrive", "terminal_disposition", "silence_disposition"} {
			if intent, ok := job[key].(map[string]any); ok && intent["state"] != "completed" && intent["state"] != "failed_held" {
				c.open = true
			}
		}
	}
	return c
}

func (c *pollCounts) project(s synchttp.Status, completed bool, r *synchttp.Result) synchttp.Status {
	s.Failed = c.failed + c.held
	if completed {
		s.Segments, s.Successful = r.Total, r.Total
	}
	switch {
	case !completed && c.held > 0 && c.failed == 0:
		s.State = "processing"
		if !c.open && c.committed+c.held == s.Segments {
			s.Successful, s.Reason, s.Poll = c.committed, "batch_unit_held", new(300000)
			s.Result = &synchttp.Result{Failed: s.Failed, Total: s.Segments}
		}
	case s.Failed > 0:
		s.State, s.Poll = "failed", new(0)
	case completed:
		s.State, s.Result, s.Poll = "completed", r, new(0)
	default:
		if c.active {
			s.State = "processing"
		}
		if c.allowance > 0 && c.allowance+c.committed == s.Segments {
			s.Reason, s.Poll = "allowance_held", new(300000)
		}
	}
	return s
}

func (c *pollCounts) count(job map[string]any) {
	switch job["state"] {
	case "committed":
		c.committed++
		c.active = true
	case "leased", "result_ready":
		c.active = true
	case "allowance_held":
		c.allowance++
	case "quarantine_parked":
		c.held++
	case "quarantined":
		switch job["recovery_state"] {
		case "held", "running", "prepared":
			c.active = true
		case "failed_held":
			c.held++
		default:
			c.failed++
		}
	case "dead":
		if job["dead_letter_reason"] == "input_expiring" {
			c.expiring++
			if job["input_expiring_leg"] == "gpu" {
				c.missing++
			}
		}
		if job["dead_letter_reason"] == "held_expired" {
			c.held++
		}
		if job["merge_pending"] == true {
			c.redrive = true
		}
	}
}

// Original-only receipts need two authority reads around object verification.
func (p *pollReader) pollWAL(tx *docstore.Tx, row map[string]any, uid, id string) (synchttp.Status, error) {
	if row["owner_id"] != uid || row["state"] != "accepted" {
		return synchttp.Status{}, nil
	}
	if row["schema"] == originalOnly || row["purpose"] == originalOnly || row["settlement"] == originalOnly {
		return p.originalStatus(tx, row, uid, id)
	}
	if row["schema"] != "record_wal_handoff_v1" {
		return synchttp.Status{}, synchttp.ErrUnavailable
	}
	switch row["version"] {
	case int64(1), float64(1), true:
	default:
		return synchttp.Status{}, synchttp.ErrUnavailable
	}
	if _, ok := row["job_id"]; !ok {
		return synchttp.Status{}, synchttp.ErrInvalidStatus
	}
	if row["job_id"] != id {
		return synchttp.Status{}, synchttp.ErrUnavailable
	}
	if !p.skipSources(uid) {
		_, hasConversation := row["conversation_id"]
		_, hasGeneration := row["privacy_generation"]
		if !hasConversation || !hasGeneration {
			return synchttp.Status{}, synchttp.ErrInvalidStatus
		}
		deleted, err := pollSources(tx, uid, []map[string]any{row}, &synchttp.Result{})
		if err != nil {
			return synchttp.Status{}, err
		}
		if deleted {
			return synchttp.Status{}, synchttp.ErrPrivacyBlocked
		}
	}
	n, ok := handoffFiles(row["files"])
	if !ok {
		return synchttp.Status{}, synchttp.ErrInvalidStatus
	}
	s := synchttp.Status{JobID: id, Lane: "backfill", State: "processing", Files: n, Poll: new(300000), Reason: "source_alignment_pending"}
	if pollFlag(row, "settled_at") {
		s.State, s.Reason, s.Poll, s.Result = "completed", "source_alignment_settled", new(0), &synchttp.Result{}
	}
	return s, nil
}

// The v1 handoff computes len(files) without validating a list first.
func handoffFiles(v any) (int, bool) {
	switch files := v.(type) {
	case []any:
		return len(files), true
	case []byte:
		return len(files), true
	case map[string]any:
		return len(files), true
	case string:
		return utf8.RuneCountInString(files), true
	}
	return 0, false
}

func (p *pollReader) pollMember(tx *docstore.Tx, uid string, s synchttp.Status, row, ledger map[string]any) (synchttp.Status, error) {
	if row["job_id"] != s.JobID {
		return s, synchttp.ErrUnavailable
	}
	user, err := pollUser(tx, uid, row["privacy_generation"])
	if err != nil {
		return s, err
	}
	deleted, err := pollDeleted(tx, uid, pollValue[string](row["conversation_id"]), user)
	if err != nil {
		return s, err
	}
	if deleted {
		return s, synchttp.ErrPrivacyBlocked
	}
	s.Files, s.Segments = int(pollValue[int64](row["files"])), 0
	result := pollValue[map[string]any](ledger["result"])
	complete, _ := validPollResult(result)
	if complete && ledger["status"] == "completed" {
		raw, e := json.Marshal(result)
		if e != nil {
			return s, e
		}
		if e = json.Unmarshal(raw, &s.Result); e != nil {
			return s, e
		}
		s.State, s.Poll = "completed", new(0)
		n := int(pollValue[int64](row["original_units"]))
		s.Segments, s.Successful, s.Processed = n, n, n
		return s, nil
	}
	target := pollValue[string](row["coalesce_target"])
	if target == "" {
		return s, nil
	}
	if synchttp.SessionHandle(target) {
		p.memberSession = target
		return s, nil
	}
	group, err := p.batchStatus(tx, uid, target, true)
	if err != nil || group.JobID == "" {
		return s, err
	}
	group.JobID, group.Files, group.Segments = s.JobID, s.Files, int(pollValue[int64](row["original_units"]))
	if group.State == "completed" {
		group.Processed, group.Successful = group.Segments, group.Segments
		if group.Result != nil {
			group.Result.Total = group.Segments
		}
		if ledger["status"] != "completed" {
			p.member = row
			return group, errPollCheckpoint
		}
		return group, nil
	}
	group.Processed, group.Successful, group.Failed, group.Result = 0, 0, 0, nil
	if group.State == "failed" {
		group.Failed = group.Segments
	}
	return group, nil
}

func pollTruthy(v any) bool {
	switch value := v.(type) {
	case []any:
		return len(value) > 0
	case map[string]any:
		return len(value) > 0
	default:
		return v != nil && v != false && v != "" && v != int64(0) && v != float64(0)
	}
}
