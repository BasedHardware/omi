package reviewworktailstore

import (
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const attention = "processing_attention_items"

type claim struct {
	id       string
	job      RetryJob
	owned    bool
	response doc
}

func revision(d doc) string {
	return fmt.Sprintf("%d:%d:%s", num(d["finalization_revision"]), num(d["sync_content_revision"]), str(d["finalization_job_id"]))
}

func claimPath(id, rev string) []string {
	return []string{"conversations", id, "processing_retry_claims", hash(id + ":" + rev)}
}

func (t *transaction) eligible(item doc) bool {
	if item["active"] != true {
		return false
	}
	start := stamp(item["created_at"])
	if start.IsZero() || start.Add(7*24*time.Hour).After(t.now) {
		return true
	}
	op := t.get(claimPath(str(item["conversation_id"]), str(item["generation"]))...)
	return stamp(op["completed_at"]).After(t.now.Add(-7*24*time.Hour)) || stamp(op["created_at"]).After(t.now.Add(-7*24*time.Hour)) || op["state"] == "in_progress" && stamp(op["lease_expires_at"]).After(t.now)
}

func (t *transaction) visible(limit int) []string {
	ids := []string{}
	for _, r := range t.matching(attention, "active", true, limit) {
		item := r.Fields
		if item["active"] != true {
			continue
		}
		if limit == 0 {
			break
		}
		limit--
		conversation := t.get("conversations", str(item["conversation_id"]))
		if hidden(conversation) || str(obj(conversation["structured"])["overview"]) != "" {
			item["active"], item["resolved_at"] = false, t.now
			t.put(item, attention, rowID(r))
			continue
		}
		if t.eligible(item) {
			ids = append(ids, rowID(r))
		}
	}
	return ids
}

func (t *transaction) claim(id, key string) (claim, error) {
	item := t.get(attention, id)
	if item == nil {
		return claim{}, api.Missing("Attention item not found")
	}
	cid := str(item["conversation_id"])
	raw := t.get("conversations", cid)
	if hidden(raw) {
		return claim{}, api.Missing("Attention item not found")
	}
	rev := revision(raw)
	if rev != item["generation"] {
		return claim{}, notRetryable()
	}
	p := claimPath(cid, rev)
	keyPath := append(slices.Clone(p), "keys", hash(key))
	if key != "" {
		if saved := t.get(keyPath...); saved != nil {
			old := t.get(append(p, "attempts", str(saved["operation_id"]))...)
			if old == nil {
				return claim{}, notRetryable()
			}
			return claim{response: pick(old, "operation_id state")}, nil
		}
	}
	current := t.get(p...)
	own := current == nil || current["state"] == "failed" || current["state"] == "in_progress" && !stamp(current["lease_expires_at"]).After(t.now)
	if own {
		if item["active"] != true || item["retryable"] != true && (current["state"] != "failed" || obj(item["retry"])["state"] != "failed") {
			return claim{}, notRetryable()
		}
		current = t.reserve(p, current, rev)
		item["retryable"] = true
	}
	op := str(current["operation_id"])
	t.put(current, append(p, "attempts", op)...)
	if key != "" {
		t.put(doc{"operation_id": op}, keyPath...)
	}
	item["retry"] = pick(current, "state operation_id")
	t.put(item, attention, id)
	return claim{id: id, job: RetryJob{cid, rev, op}, owned: own, response: pick(current, "state operation_id")}, nil
}

func notRetryable() error {
	return &apix.Error{Status: 409, Reason: "tail_conflict", Raw: []byte(`{"state":"not_retryable"}`), Header: map[string]string{"Content-Type": "application/json"}}
}

func (t *transaction) reserve(p []string, current doc, rev string) doc {
	attempt := int64(1)
	if current != nil {
		attempt = max(1, num(current["attempt"])) + 1
	}
	if current["state"] == "in_progress" {
		current["state"], current["failure_code"], current["completed_at"] = "failed", "lease_expired", t.now
		t.put(current, append(p, "attempts", str(current["operation_id"]))...)
	}
	op := doc{"operation_id": fmt.Sprintf("%s:%d", p[3], attempt), "state": "in_progress", "claim_id": p[3], "generation": rev, "conversation_id": p[1], "attempt": attempt, "created_at": t.now, "lease_expires_at": t.now.Add(30 * time.Minute)}
	t.put(op, p...)
	return op
}

func (t *transaction) batch(key string) (doc, []claim) {
	if prior := t.get("processing_retry_batches", hash(key)); prior != nil {
		return obj(prior["response"]), nil
	}
	owned := []claim{}
	operations := []doc{}
	for _, id := range t.visible(-1) {
		if t.get(attention, id)["retryable"] != true {
			continue
		}
		cl, err := t.claim(id, "batch:"+key)
		if err != nil {
			continue
		}
		row := maps.Clone(cl.response)
		row["id"] = id
		operations = append(operations, row)
		if cl.owned {
			owned = append(owned, cl)
		}
	}
	out := doc{"operations": operations}
	t.put(doc{"response": out}, "processing_retry_batches", hash(key))
	return out, owned
}

// Processing reserves attempts atomically before calling the reprocessor.
func (s *Store) Processing(ctx context.Context, c apix.Call, q api.Request) (api.Document, error) {
	if q.Op == api.Pending {
		return s.pending(ctx, c)
	}
	var owned []claim
	out, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		owned = nil
		if q.Op == api.RetryAll {
			result, jobs := t.batch(str(q.Body["idempotency_key"]))
			owned = jobs
			return result, nil
		}
		cl, err := t.claim(q.ID, q.Key)
		if cl.owned {
			owned = append(owned, cl)
		}
		return cl.response, err
	})
	if err != nil {
		return nil, err
	}
	for _, cl := range owned {
		state, err := s.execute(ctx, c, cl)
		if q.Op == api.Retry {
			if err != nil {
				return nil, err
			}
			out["state"] = state
		}
	}
	return out, nil
}

func (s *Store) execute(ctx context.Context, c apix.Call, cl claim) (string, error) {
	job := cl.job
	p := claimPath(job.ConversationID, job.Generation)
	check, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		current := t.get(p...)
		conv := t.get("conversations", job.ConversationID)
		live := current["operation_id"] == job.OperationID && current["state"] == "in_progress" && stamp(current["lease_expires_at"]).After(t.now) && !hidden(conv) && revision(conv) == job.Generation
		return doc{"live": live, "resolved": str(obj(conv["structured"])["overview"]) != ""}, nil
	})
	if err != nil {
		return "", err
	}
	state := "failed"
	var runErr error
	if check["live"] == true {
		ok := check["resolved"] == true
		if !ok {
			ok, runErr = s.effects.Reprocess(ctx, c, job)
		}
		if ok && runErr == nil {
			state = "succeeded"
		}
	}
	_, err = s.run(ctx, c, func(t *transaction) (doc, error) {
		current := t.get(p...)
		if current["operation_id"] != job.OperationID || current["state"] != "in_progress" {
			return doc{}, nil
		}
		current["state"], current["completed_at"] = state, t.now
		t.put(current, p...)
		t.put(current, append(p, "attempts", job.OperationID)...)
		if item := t.get(attention, cl.id); item != nil && item["generation"] == job.Generation {
			item["retry"] = pick(current, "state operation_id")
			if state == "succeeded" {
				item["active"] = false
			}
			t.put(item, attention, cl.id)
		}
		return doc{}, nil
	})
	if err != nil {
		return "", err
	}
	return state, runErr
}

func (s *Store) pending(ctx context.Context, c apix.Call) (doc, error) {
	var items []doc
	var seen map[string]bool
	out, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		items = []doc{}
		seen = map[string]bool{}
		unseen := 0
		for _, id := range t.visible(100) {
			if t.get(attention, id)["seen"] != true {
				unseen++
			}
		}
		var candidates []docstore.ScanRow
		if s.HomeToday {
			candidates = t.scan("conversations")
		} else {
			candidates = t.matching("conversations", "status", "processing", 0)
		}
		for _, row := range candidates {
			d := row.Fields
			id := rowID(row)
			rowView := pendingProjection(id, d, s.HomeToday, t.now)
			if rowView == nil {
				continue
			}
			seen[id] = true
			items = append(items, rowView)
			if len(items) == 100 {
				break
			}
		}
		return doc{"enabled": true, "home_processing_today": s.HomeToday, "attention_unseen_count": unseen}, nil
	})
	if err != nil {
		return nil, err
	}
	jobs, err := s.syncJobs(ctx, c, seen)
	if err != nil {
		return nil, err
	}
	out["items"] = append(items, jobs...)
	return out, nil
}

func pendingProjection(id string, d doc, today bool, now time.Time) doc {
	if hidden(d) || d["finalization_status"] == "dead_letter" {
		return nil
	}
	active := d["status"] == "processing" || today && d["status"] == "merging"
	if active && d["finalization_status"] == "completed" {
		return nil
	}
	if !active && (!today || d["status"] != "completed") {
		return nil
	}
	row := pendingRow(id, d)
	if !today {
		return row
	}
	structured := obj(d["structured"])
	waiting := stamp(d["home_transcription_deadline_at"]).After(now)
	if !active && !waiting && num(d["summary_due_at"]) <= 0 {
		return nil
	}
	if !active && (str(d["user_title"]) != "" || d["summary_completed_at"] != nil || d["summary_output_present"] == true) {
		return nil
	}
	row["home_step"] = "writing_notes"
	if waiting || active && str(structured["title"]) == "" && str(structured["overview"]) == "" {
		row["home_step"], row["state"] = "transcribing", "transcribing"
	}
	return row
}

func pendingRow(id string, d doc) doc {
	state := "summarizing"
	if d["finalization_status"] == "queued" {
		state = "queued"
	}
	start := d["started_at"]
	if start == nil {
		start = d["created_at"]
	}
	updated := d["updated_at"]
	if updated == nil {
		updated = d["processing_admitted_at"]
	}
	if updated == nil {
		updated = d["created_at"]
	}
	duration := 0.0
	if start != nil {
		duration = max(0, stamp(d["finished_at"]).Sub(stamp(start)).Seconds())
	}
	return doc{"id": "conv:" + id, "kind": "conversation", "state": state, "conversation_ids": []string{id}, "started_at": start, "duration_seconds": duration, "updated_at": updated}
}

func (s *Store) syncJobs(ctx context.Context, c apix.Call, seen map[string]bool) ([]doc, error) {
	index := "pending_sync_jobs:" + c.Tenant()
	values, err := s.cache.Do(ctx, "ZREVRANGE", index, "0", "99")
	if err != nil {
		return nil, err
	}
	var jobs []doc
	recordings := map[string]bool{}
	for _, v := range values.Items {
		raw, ok, err := s.cache.Get(ctx, "sync_job:"+v.Str)
		if err != nil {
			return nil, err
		}
		var d doc
		if !ok || json.Unmarshal([]byte(raw), &d) != nil || d["uid"] != c.Tenant() || d["status"] != "queued" && d["status"] != "processing" {
			if _, err := s.cache.Do(ctx, "ZREM", index, v.Str); err != nil {
				return nil, err
			}
			continue
		}
		if job := s.syncRow(v.Str, d, seen, recordings); job != nil {
			jobs = append(jobs, job)
		}
	}
	return jobs, nil
}

func (s *Store) syncRow(id string, d doc, seen, recordings map[string]bool) doc {
	result := obj(d["result"])
	ids := []string{}
	for _, k := range []string{"new_memories", "updated_memories"} {
		for _, v := range array(result[k]) {
			ids = append(ids, str(v))
		}
	}
	if s.Ownership && str(d["target_conversation_id"]) != "" {
		ids = append(ids, str(d["target_conversation_id"]))
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	row := doc{"id": "sync:" + id, "kind": "sync_job", "state": "transcribing", "duration_seconds": 0, "updated_at": time.Unix(num(d["updated_at"]), 0).UTC()}
	if s.Ownership {
		n := len(ids)
		ids = slices.DeleteFunc(ids, func(v string) bool { return seen[v] })
		if n > 0 && len(ids) == 0 {
			return nil
		}
		count := recordingCount(ids, array(d["recording_ids"]), recordings)
		if count == 0 {
			return nil
		}
		row["recording_count"] = count
	}
	row["conversation_ids"] = ids
	start := d["started_at"]
	if start == nil {
		start = d["created_at"]
	}
	row["started_at"] = time.Unix(num(start), 0).UTC()
	if d["status"] == "queued" {
		row["state"] = "queued"
	}
	return row
}

func recordingCount(ids []string, keys []any, seen map[string]bool) int {
	if len(keys) == 0 && len(ids) == 0 {
		return 1
	}
	unique := map[string]bool{}
	if len(keys) > 0 {
		for _, v := range keys {
			unique["recording:"+str(v)] = true
		}
	} else {
		for _, id := range ids {
			unique["conversation:"+id] = true
		}
	}
	n := 0
	for k := range unique {
		if !seen[k] {
			n++
			seen[k] = true
		}
	}
	return n
}
