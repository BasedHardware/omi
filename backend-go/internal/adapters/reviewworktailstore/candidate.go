package reviewworktailstore

import (
	"context"
	"crypto/rand"
	"errors"
	"fmt"
	"maps"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Candidate validates the generation inside the same transaction as the decision.
func (s *Store) Candidate(ctx context.Context, c apix.Call, q api.Request) (api.Document, error) {
	if q.Op == api.Drain {
		return s.drain(ctx, c, q)
	}
	return s.mutate(ctx, c, q, func(t *transaction) (doc, error) {
		if q.Op == api.Accept {
			return t.accept(t.get("candidates", q.ID), obj(q.Body["summary_item"]))
		}
		proposal := q.Body
		if q.Op == api.Prepare {
			row, err := t.summary(q.Body, "")
			if err != nil {
				return nil, err
			}
			if id := str(row["target_task_id"]); id != "" {
				return t.linked(id)
			}
			proposal = proposalFor(row, "conversation", "conversation", str(q.Body["conversation_id"]))
		}
		record, err := t.create(proposal, q.Key)
		if conflict, ok := errors.AsType[*apix.Error](err); ok && q.Op == api.Create && conflict.Status == 409 {
			// The key can never succeed. Released Mac apps retry a 409 without end and drop the row after three 422s.
			return nil, &apix.Error{Status: 422, Reason: conflict.Reason, Detail: conflict.Detail}
		}
		return record, err
	})
}

func (s *Store) mutate(ctx context.Context, c apix.Call, q request, fn func(*transaction) (doc, error)) (doc, error) {
	out, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		if err := t.control(q); err != nil {
			return nil, err
		}
		return fn(t)
	})
	if err != nil {
		return nil, err
	}
	s.invalidate(ctx, c)
	return out, nil
}

func (s *Store) invalidate(ctx context.Context, c apix.Call) {
	for _, key := range []string{"fsr:s5:candidates:version:" + c.Tenant(), "staged-promote-empty:v1:version:{" + hash(c.Tenant()) + "}"} {
		if _, err := s.cache.Do(ctx, "SET", key, hash(rand.Text())[:32], "EX", "604800"); err != nil && s.CacheFailure != nil {
			s.CacheFailure()
		}
	}
}

func proposalFor(row doc, surface, kind, id string) doc {
	change := pick(row, "description due_at due priority")
	change["owner"] = "unknown"
	if v := str(row["capture_owner"]); v != "" {
		change["owner"] = v
	}
	if v := str(change["priority"]); v != "high" && v != "medium" && v != "low" {
		delete(change, "priority")
	}
	p := doc{"subject_kind": "task", "proposed_action": "create", "task_change": change, "source_surface": surface, "capture_confidence": 0.5, "ownership_confidence": 0.5, "evidence_refs": []any{doc{"kind": kind, "id": id, "scope": "canonical"}}}
	for _, k := range []string{"capture_confidence", "ownership_confidence", "reminder_origin"} {
		if row[k] != nil {
			p[k] = row[k]
		}
	}
	if surface == "legacy_staged" {
		p["compatibility"] = pick(row, "metadata category relevance_score")
	}
	return p
}

func (t *transaction) summary(ref doc, link string) (doc, error) {
	id := str(ref["conversation_id"])
	conversation := t.get("conversations", id)
	items := array(obj(conversation["structured"])["action_items"])
	n := num(ref["action_item_index"])
	if hidden(conversation) || n < 0 || n >= int64(len(items)) {
		return nil, api.Missing("Summary action item not found")
	}
	row := obj(items[n])
	if text, ok := items[n].(string); ok {
		row = doc{"description": text}
	}
	if row == nil || row["deleted"] == true {
		return nil, api.Missing("Summary action item not found")
	}
	if conversation["is_locked"] == true || row["description"] != ref["expected_description"] || row["target_task_id"] == nil && (row["completed"] == true || row["candidate_action"] == "update" || row["candidate_action"] == "complete") {
		return nil, api.Conflict("Summary action item changed; refresh the conversation")
	}
	if target := str(row["target_task_id"]); target != "" && link != "" && target != link {
		return nil, api.Conflict("Summary action item already linked")
	}
	if link != "" {
		row["target_task_id"] = link
		items[n] = row
		t.put(conversation, "conversations", id)
	}
	return row, nil
}

func (t *transaction) create(proposal doc, key string) (doc, error) {
	id := t.stable("cand", key)
	alias := t.stable("idem", key)
	signature := digest(proposal)
	old := t.get("candidate_idempotency_aliases", alias)
	if old != nil {
		if num(old["account_generation"]) != t.generation || old["request_hash"] != signature {
			return nil, api.Conflict("Idempotency key reused with different content")
		}
		id = str(old["candidate_id"])
	}
	if existing := t.get("candidates", id); existing != nil {
		if num(existing["account_generation"]) != t.generation || old == nil && existing["idempotency_key"] != alias {
			return nil, api.Conflict("Candidate identity conflict")
		}
		return existing, nil
	}
	if old != nil {
		return nil, api.Conflict("Missing candidate receipt")
	}
	if proposal["proposed_action"] == "create" && proposal["subject_kind"] == "task" {
		claim := t.stable("pending", semantic(proposal))
		existing := str(t.get("candidate_pending_claims", claim)["candidate_id"])
		if existing != "" {
			prior := t.get("candidates", existing)
			if t.reusable(prior, proposal) {
				mergeEvidence(prior, proposal)
				t.put(prior, "candidates", existing)
				t.put(doc{"account_generation": t.generation, "created_at": t.now, "request_hash": signature, "candidate_id": existing}, "candidate_idempotency_aliases", alias)
				return prior, nil
			}
		}
		t.put(doc{"candidate_id": id}, "candidate_pending_claims", claim)
	}
	record := maps.Clone(proposal)
	maps.Copy(record, doc{"candidate_id": id, "status": "pending", "account_generation": t.generation, "idempotency_key": alias, "created_at": t.now, "expires_at": t.now.Add(48 * time.Hour)})
	t.put(record, "candidates", id)
	t.put(doc{"account_generation": t.generation, "created_at": t.now, "request_hash": signature, "candidate_id": id}, "candidate_idempotency_aliases", alias)
	return record, nil
}

func (t *transaction) accept(candidate, summary doc) (doc, error) {
	if candidate == nil {
		return nil, api.Missing("Candidate or task not found")
	}
	id := str(candidate["candidate_id"])
	if id == "" || num(candidate["account_generation"]) != t.generation {
		return nil, api.Conflict("Account generation mismatch")
	}
	fresh := candidate["status"] == "pending"
	if !fresh && candidate["status"] != "accepted" {
		return nil, api.Conflict("Candidate already resolved")
	}
	if fresh {
		if lapsed(candidate, t.now) {
			return nil, api.Conflict("Candidate expired")
		}
		if t.blocked(id) {
			return nil, api.Conflict("Candidate resolution in progress")
		}
		task, err := t.applyTask(candidate)
		if err != nil {
			return nil, err
		}
		candidate["status"], candidate["resolved_at"] = "accepted", t.now
		candidate["result_task_id"], candidate["result_workstream_id"] = task["id"], task["workstream_id"]
		t.put(candidate, "candidates", id)
		t.put(doc{"outbox_id": id, "attempt_count": 0, "candidate_id": id, "task_id": task["id"], "account_generation": t.generation, "status": "pending", "created_at": t.now, "updated_at": t.now}, "candidate_integration_outbox", id)
	}
	if summary != nil {
		if !matches(candidate, summary) {
			return nil, api.Conflict("Summary action item mismatch")
		}
		if _, err := t.summary(summary, str(candidate["result_task_id"])); err != nil {
			return nil, err
		}
	}
	return doc{"candidate_id": id, "receipt_id": "receipt_" + hash(fmt.Sprintf("%s\x1f%d\x1faccepted", id, t.generation))[:32], "status": "accepted", "newly_resolved": fresh, "resolved_at": candidate["resolved_at"], "task_id": candidate["result_task_id"], "workstream_id": candidate["result_workstream_id"], "creation_receipt": candidate["creation_receipt"]}, nil
}

func matches(d, ref doc) bool {
	for _, v := range array(d["evidence_refs"]) {
		e := obj(v)
		if e["kind"] == "conversation" && e["id"] == ref["conversation_id"] && obj(d["task_change"])["description"] == ref["expected_description"] {
			return true
		}
	}
	return false
}

func (t *transaction) applyTask(d doc) (doc, error) {
	cid := str(d["candidate_id"])
	change := obj(d["task_change"])
	proposal := obj(d["workstream_proposal"])
	if proposal != nil {
		change = obj(proposal["anchor_task"])
	}
	id := str(d["task_id"])
	var task doc
	if d["proposed_action"] == "create" {
		id = t.stable("task", cid)
		if t.get("action_items", id) != nil || str(change["description"]) == "" {
			return nil, api.Conflict("Candidate task conflict")
		}
		task = t.newTask(id, change["description"], d["goal_id"], str(d["source_surface"]))
		maps.Copy(task, pick(d, "candidate_id idempotency_key capture_confidence ownership_confidence reminder_origin"))
		task["workstream_id"], task["provenance"], task["owner"] = d["workstream_id"], d["evidence_refs"], "unknown"
	} else {
		task = t.get("action_items", id)
		if hidden(task) {
			return nil, api.Missing("Candidate or task not found")
		}
		if !t.current(task) {
			return nil, api.Conflict("Account generation mismatch")
		}
	}
	if err := t.goal(task["goal_id"]); err != nil {
		return nil, err
	}
	if proposal != nil {
		wid := t.stable("workstream", cid)
		if err := t.thread(wid, cid, task, proposal); err != nil {
			return nil, err
		}
		task["workstream_id"] = wid
	}
	if wid := str(task["workstream_id"]); wid != "" {
		w := t.get("workstreams", wid)
		if w == nil || !t.current(w) || w["goal_id"] != task["goal_id"] {
			return nil, api.Conflict("Invalid workstream link")
		}
	}
	maps.Copy(task, pick(change, "description status owner due due_at due_confidence priority recurrence_rule recurrence_parent_id superseded_by"))
	task["updated_at"], task["account_generation"] = t.now, t.generation
	task["completed"] = task["status"] == "completed"
	if task["completed"] == true {
		task["completed_at"] = t.now
	}
	t.put(task, "action_items", id)
	return task, nil
}

func (s *Store) drain(ctx context.Context, c apix.Call, q request) (doc, error) {
	var ids []string
	_, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		if err := t.control(q); err != nil {
			return nil, err
		}
		ids = nil
		for _, r := range t.matching("candidate_integration_outbox", "status", "pending", 0) {
			d := r.Fields
			if d["status"] == "pending" && num(d["account_generation"]) == t.generation && str(d["task_id"]) != "" && str(d["candidate_id"]) == rowID(r) {
				ids = append(ids, rowID(r))
			}
			if len(ids) == q.Limit {
				break
			}
		}
		return doc{}, nil
	})
	if err != nil {
		return nil, err
	}
	scheduled := 0
	for _, id := range ids {
		if s.effects.Schedule(ctx, c, id, q.Generation) != nil {
			continue
		}
		if err := s.ack(ctx, c, q, id); err != nil {
			return nil, err
		}
		scheduled++
	}
	return doc{"scheduled": scheduled}, nil
}

func (s *Store) ack(ctx context.Context, c apix.Call, q request, id string) error {
	_, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		if err := t.control(q); err != nil {
			return nil, err
		}
		d := t.get("candidate_integration_outbox", id)
		if d["status"] == "pending" && num(d["account_generation"]) == t.generation {
			d["status"] = "scheduled"
			t.put(d, "candidate_integration_outbox", id)
		}
		return doc{}, nil
	})
	return err
}
