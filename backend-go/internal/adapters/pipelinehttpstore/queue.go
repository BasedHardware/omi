package pipelinehttpstore

import (
	"fmt"
	"math"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func failurePatch(m row, now float64) row {
	attempt := int(number(m["attempt"]))
	if attempt >= 5 {
		return row{"state": "quarantined", "quarantine_reason": "worker_failed", "recovery_state": "held", "quarantined_at": now, "merge_pending": false, "lease_until": 0, "token": ""}
	}
	start := m["retry_started_at"]
	if start == nil {
		start = now
	}
	delay := min(600, 5<<min(7, max(0, attempt-1)))
	return row{"state": "retry", "failure": "worker_failed", "available_at": now + float64(delay), "retry_started_at": start, "lease_until": 0, "token": ""}
}

func held(m row, now float64) bool {
	dead := m["state"] == "dead" && (m["dead_letter_reason"] == "held_expired" || m["dead_letter_reason"] == "input_expiring")
	parked := m["state"] == "quarantine_parked" && m["recovery_state"] == "parked"
	if !dead && !parked && m["state"] != "quarantined" {
		return false
	}
	if !parked && m["recovery_state"] != "held" && m["recovery_state"] != "failed_held" {
		return false
	}
	if m["quarantine_reason"] != "worker_failed" || as[row](m["stt_route"])["stt_route"] == "provider" || m["result"] != nil || !dead && m["merge_pending"] != false {
		return false
	}
	if text(m["token"]) != "" || number(m["lease_until"]) > now || number(m["recovery_until"]) > now {
		return false
	}
	if intent := as[row](m["recovery"]); len(intent) > 0 && intent["settled_at"] == nil {
		return false
	}
	for _, k := range []string{"silence_disposition", "terminal_disposition", "speech_redrive"} {
		if x := as[row](m[k]); len(x) > 0 && x["state"] != "completed" && x["state"] != "failed_held" {
			return false
		}
	}
	return true
}

// Legacy admissions have only enqueued_at. A valid replacement clock takes precedence.
// Only session-staging/ inputs still have an age Delete; every other staged input is kept.
func retainedInput(m row, now float64) bool {
	const terminalSeconds = 59 * 86400 // backend/config/batch_pipeline_retention.py
	uri := text(m["audio_uri"])
	if !strings.HasPrefix(uri, "gs://based-hardware-batch-pipeline-staging/") {
		return false
	}
	for _, field := range []string{"audio_staged_at", "enqueued_at"} {
		switch m[field].(type) {
		case float64, int64:
			stamp := number(m[field])
			if stamp > 0 && !math.IsInf(stamp, 0) {
				return !strings.Contains(uri, "/session-staging/") || now-stamp < terminalSeconds
			}
		}
	}
	return false
}

func redrive(m row, action string, now float64) (row, bool) {
	if m["projection_blocked"] == true {
		return nil, false
	}
	patch := row{"state": "ready", "available_at": now, "token": "", "lease_until": 0, "failure": ""}
	if action == "redrive-dead" && (m["state"] != "dead" || m["merge_pending"] != true) {
		return nil, false
	}
	if action == "requeue-quarantined" || m["dead_letter_reason"] == "held_expired" {
		if m["state"] == "quarantine_parked" {
			if !retainedInput(m, now) {
				return nil, false
			}
			patch["quarantine_parked_at"], patch["recovery_state"] = docstore.DeleteField, docstore.DeleteField
		}
		patch["held_requeued_at"] = now
		patch["service_recovery"] = true
		patch["merge_pending"] = true
		return patch, held(m, now)
	}
	if m["retry_started_at"] == nil {
		patch["retry_started_at"] = now
	}
	return patch, true
}

func queueRef(stage string, m row) (docstore.Ref, error) {
	return docstore.Doc("batch_pipeline_"+stage+"_queues", fmt.Sprintf("%d_%s", int(number(m["priority"])), text(m["owner_key"])))
}

// detachHead refuses to take a linked job out of order.
func detachHead(tx *docstore.Tx, stage string, m row) (bool, error) {
	if m["owner_key"] == nil {
		return true, nil
	}
	ref, err := queueRef(stage, m)
	if err != nil {
		return false, err
	}
	var q row
	if _, err = tx.Get(ref, &q); err != nil {
		return false, err
	}
	if text(q["head"]) == "" || q["head"] != m["segment_id"] {
		return false, nil
	}
	patch := row{"head": text(m["next"])}
	if patch["head"] == "" {
		patch["tail"] = ""
		patch["continuing"] = false
	}
	return true, tx.Update(ref, patch)
}

func enqueue(tx *docstore.Tx, stage, id string, m, patch row) (bool, error) {
	if patch["held_requeued_at"] != nil {
		ref, err := docstore.Doc("batch_pipeline_"+stage+"_results", id)
		if err != nil {
			return false, err
		}
		var result row
		if exists, e := tx.Get(ref, &result); e != nil || exists {
			return false, e
		}
	}
	key := text(m["owner_key"])
	if key == "" {
		return true, nil
	}
	if len(key) < 8 {
		return false, nil
	}
	shard, err := strconv.ParseUint(key[:8], 16, 32)
	if err != nil {
		return false, err
	}
	control, err := docstore.Doc("batch_pipeline_"+stage+"_control", fmt.Sprintf("scheduler_%02d", shard%64))
	if err != nil {
		return false, err
	}
	ref, err := queueRef(stage, m)
	if err != nil {
		return false, err
	}
	var q, ctrl row
	if _, err = tx.Get(ref, &q); err != nil {
		return false, err
	}
	if _, err = tx.Get(control, &ctrl); err != nil {
		return false, err
	}
	patch["next"] = ""
	if tail := text(q["tail"]); tail != "" {
		return appendTail(tx, stage, id, m, ref, tail)
	}
	return activate(tx, ref, control, key, id, m, ctrl)
}

func appendTail(tx *docstore.Tx, stage, id string, m row, ref docstore.Ref, tail string) (bool, error) {
	prior, e := docstore.Doc(jobs(stage), tail)
	if e != nil {
		return false, e
	}
	var last row
	if _, e = tx.Get(prior, &last); e != nil {
		return false, e
	}
	if last["owner_id"] != m["owner_id"] || last["state"] != "ready" || text(last["next"]) != "" || tail == id {
		return false, nil
	}
	if e = tx.Update(prior, row{"next": id}); e != nil {
		return false, e
	}
	return true, tx.Update(ref, row{"tail": id})
}

func activate(tx *docstore.Tx, ref, control docstore.Ref, key, id string, m, ctrl row) (bool, error) {
	priority := strconv.Itoa(int(number(m["priority"])))
	rings := as[row](ctrl["rings"])
	if rings == nil {
		rings = row{}
	}
	ring := as[[]any](rings[priority])
	entry := priority + "_" + key
	if !slices.Contains(ring, any(entry)) {
		rings[priority] = append(ring, entry)
	}
	prefix := "p" + priority + "_"
	if err := tx.Merge(control, row{"rings": rings, prefix + "active": true, prefix + "batch_available_at": 0, prefix + "live_available_at": 0}); err != nil {
		return false, err
	}
	return true, tx.Set(ref, row{"head": id, "tail": id, "continuing": false, "deficit": 0.0})
}
