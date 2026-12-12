package chatextrasstore

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"math"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (s *Store) restore(ctx context.Context, c apix.Call, i Inverse) (bool, error) {
	switch i.Kind {
	case "memory", "memory_edit", "memory_deleted", "memory_closed":
		return s.Effects.RestoreMemory(ctx, c, i)
	case "person", "conversation", "task":
	default:
		return false, nil
	}
	uid := c.Tenant()
	collection := map[string]string{"task": "action_items", "person": "people", "conversation": "conversations"}[i.Kind]
	ref, err := docstore.Doc("users", uid, collection, i.ID)
	if err != nil {
		return false, err
	}
	var applied bool
	err = s.DB.Fenced(ctx, c, uid, func(tx *docstore.Tx) error {
		data, e := get(tx, ref)
		applied = false
		if e != nil || len(data) == 0 {
			return e
		}
		before := value[row](i.Before)
		if snapshot, ok := before["_snapshot"].(row); ok {
			applied, e = restoreSnapshot(tx, uid, ref, data, i, snapshot)
		} else if i.Kind == "task" {
			applied, e = s.channelTask(tx, ref, data, i, before)
		}
		return e
	})
	if err != nil || !applied {
		return false, err
	}
	if i.Kind == "task" {
		const invalidate = `redis.call("INCR", KEYS[1]);return redis.call("EXPIRE",KEYS[1],604800)`
		if _, e := s.Redis.Do(ctx, "EVAL", invalidate, "1", "ail:ver:"+uid); e != nil {
			// Derived pages expire independently if Redis is down.
			return true, s.Effects.Refresh(ctx, c, i)
		}
	}
	return true, s.Effects.Refresh(ctx, c, i)
}

func same(a, b any) bool {
	x, err := json.Marshal(a)
	y, e := json.Marshal(b)
	return err == nil && e == nil && bytes.Equal(x, y)
}

func unpackValue(value any) (any, error) {
	switch v := value.(type) {
	case row:
		if len(v) == 1 {
			if ts, ok := v["__chat_datetime__"].(string); ok {
				return time.Parse(time.RFC3339Nano, ts)
			}
			if raw, ok := v["__chat_bytes__"].(string); ok {
				return base64.StdEncoding.DecodeString(raw)
			}
		}
		for k, x := range v {
			decoded, err := unpackValue(x)
			if err != nil {
				return nil, err
			}
			v[k] = decoded
		}
	case []any:
		for j, x := range v {
			decoded, err := unpackValue(x)
			if err != nil {
				return nil, err
			}
			v[j] = decoded
		}
	}
	return value, nil
}

func restoreSnapshot(tx *docstore.Tx, uid string, ref docstore.Ref, data row, i Inverse, before row) (bool, error) {
	fields := map[string]string{"conversation": "structured user_title user_overview user_corrections user_corrections_compressed", "task": "description completed completed_at due_at status due updated_at deleted deleted_at", "person": "name aliases updated_at"}
	after := value[row](i.After)
	expected, ok := after["_snapshot"].(row)
	if !ok {
		return false, nil
	}
	current := row{}
	for k := range strings.FieldsSeq(fields[i.Kind]) {
		if v, exists := data[k]; exists {
			current[k] = v
		}
		delete(data, k)
		if v, exists := before[k]; exists {
			decoded, err := unpackValue(v)
			if err != nil {
				return false, err
			}
			data[k] = decoded
		}
	}
	decoded, err := unpackValue(expected)
	if err != nil || !same(current, decoded) {
		return false, err
	}
	if i.Kind == "person" {
		if e := bump(tx, uid); e != nil {
			return false, e
		}
	}
	if i.Kind == "conversation" {
		restoreSummary(data)
	}
	return true, tx.Set(ref, data)
}

func (s *Store) channelTask(tx *docstore.Tx, ref docstore.Ref, data row, i Inverse, before row) (bool, error) {
	data["id"] = i.ID
	normalizeTask(data)
	if !same(data, i.After) {
		return false, nil
	}
	if i.Before == nil {
		return true, tx.Delete(ref)
	}
	if before == nil {
		return false, errors.New("invalid task inverse")
	}
	patch := row{"completed": before["completed"] == true, "updated_at": s.Clock.Now().UTC(), "due": nil, "status": "active"}
	if before["description"] != nil {
		patch["description"] = before["description"]
	}
	if before["completed"] == true {
		patch["status"] = "completed"
	}
	for _, k := range []string{"due_at", "completed_at"} {
		patch[k] = before[k]
		if stamp, ok := before[k].(string); ok {
			parsed, err := time.Parse(time.RFC3339Nano, stamp)
			if err != nil {
				return false, err
			}
			patch[k] = parsed
		}
	}
	return true, tx.Update(ref, patch)
}

func bump(tx *docstore.Tx, uid string) error {
	gen, e := docstore.Doc("users", uid, "people_meta", "generation")
	if e != nil {
		return e
	}
	meta, e := get(tx, gen)
	if e != nil {
		return e
	}
	add(meta, "generation", 1)
	if e = tx.Set(gen, meta); e != nil {
		return e
	}
	return nil
}

// Channel receipts contain the public, default-filled row, including Python datetime strings.
func normalizeTask(data row) {
	defaults := row{"status": "active", "owner": "unknown", "source": "legacy", "provenance": []any{}, "sort_order": 0, "indent_level": 0}
	if data["completed"] == true {
		defaults["status"] = "completed"
	}
	for k, v := range defaults {
		if _, ok := data[k]; !ok {
			data[k] = v
		}
	}
	if data["completed"] == nil {
		data["completed"] = data["status"] == "completed"
	}
	for _, k := range []string{"created_at", "updated_at", "completed_at", "due_at"} {
		if stamp, ok := data[k].(time.Time); ok {
			layout := "2006-01-02 15:04:05"
			if stamp.Nanosecond() != 0 {
				layout += ".000000"
			}
			data[k] = stamp.UTC().Format(layout + "-07:00")
		}
	}
}

// restoreSummary runs after the reversible fields have been restored. Undo
// preserves the original acceptance clock, even when its deadline has passed.
func restoreSummary(d row) {
	if d["user_title"] != nil || d["user_overview"] != nil {
		d["summary_due_at"] = nil
		return
	}
	if d["summary_due_at"] != nil || !summaryEligible(d) {
		return
	}
	switch d["summary_first_pending_at"].(type) {
	case int64, float64:
		accepted := number(d["summary_first_pending_at"])
		deadline := number(value[row](d["first_summary_policy"])["first_summary_deadline_seconds"])
		if !(deadline > 0) {
			deadline = 120
		}
		if due := accepted + deadline; !math.IsNaN(due) && !math.IsInf(due, 0) {
			d["summary_due_at"] = due
		}
	}
}

func summaryEligible(d row) bool {
	if d["status"] != "completed" || d["processing_state"] == "local_pending" || d["summary_completed_at"] != nil {
		return false
	}
	for _, k := range []string{"deleted", "discarded", "is_locked", "deferred", "terminal_no_derived_effects", "client_processing", "summary_output_present"} {
		if d[k] == true {
			return false
		}
	}
	if level, ok := d["data_protection_level"]; ok && level != "standard" && level != "enhanced" {
		return false
	}
	provenance, ok := d["summary_title_provenance"]
	if !ok {
		provenance = value[row](d["structured"])["title_provenance"]
	}
	if provenance != "server_minimum" {
		return false
	}
	decision := value[row](d["relevance_decision"])
	if decision["verdict"] == "keep" && decision["decided_by"] == "rule" && decision["reason"] == "content_below_floor" {
		return false
	}
	switch d["summary_blocked_reason"] {
	case "blocked_byok", "empty_output_exhausted", "empty_output_lifetime_exhausted":
		return false
	}
	return summaryOwner(d)
}

func summaryOwner(d row) bool {
	switch d["finalization_status"] {
	case "queued", "leased", "blocked_byok":
		return false
	}
	engine, pinned := d["finalization_engine"]
	_, epoch := d["finalization_owner_epoch"]
	if pinned || epoch {
		if engine != "python" || value[int64](d["finalization_owner_epoch"]) <= 0 {
			return false
		}
	}
	// Do not enroll debt owned by a finalizer.
	return d["finalization_job_id"] == nil || d["finalization_job_id"] == ""
}
