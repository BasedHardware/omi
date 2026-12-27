package stagedtaskstore

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type document = map[string]any

func stable(prefix string, parts ...string) string {
	sum := sha256.Sum256([]byte(strings.Join(parts, "\x1f")))
	return prefix + "_" + hex.EncodeToString(sum[:16])
}

// Python's json.dumps(sort_keys=True, separators=(',', ':')) uses ASCII escapes.
func canonical(value any) (string, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(value); err != nil {
		return "", err
	}
	var out strings.Builder
	for _, r := range strings.TrimSuffix(buf.String(), "\n") {
		if r < 127 {
			out.WriteRune(r)
			continue
		}
		for _, u := range utf16.Encode([]rune{r}) {
			fmt.Fprintf(&out, "\\u%04x", u)
		}
	}
	return out.String(), nil
}

func iso(t time.Time) string {
	if t.Nanosecond() == 0 {
		return t.UTC().Format("2006-01-02T15:04:05+00:00")
	}
	return t.UTC().Format("2006-01-02T15:04:05.000000+00:00")
}

func semantic(change, proposal document) (string, error) {
	text := strings.TrimSpace(stringField(change, "description"))
	text = strings.TrimSuffix(strings.TrimPrefix(text, "[screen] "), " [screen]")
	due := ""
	if at, ok := instant(change["due_at"]); ok {
		due = iso(at)
	}
	data := document{"description": strings.ToLower(strings.TrimSpace(text)), "due_at": due, "owner": change["owner"]}
	for _, key := range []string{"goal_id", "workstream_id", "recurrence_rule", "recurrence_parent_id"} {
		data[key] = stringField(change, key)
	}
	var payload any = data
	if proposal["reminder_origin"] != nil {
		scope := []string{}
		if refs, ok := proposal["evidence_refs"].([]any); ok {
			for _, v := range refs {
				ref := object(v)
				if ref["kind"] == "conversation" {
					scope = append(scope, stringField(ref, "id"))
				}
			}
		}
		slices.Sort(scope)
		var precision any
		if detail := object(change["due"]); detail != nil {
			var expression any
			if detail["kind"] == "unresolved" {
				expression = detail["expression"]
			}
			precision = []any{detail["kind"], detail["date"], detail["timezone"], expression}
		}
		payload = []any{data, scope, precision}
	}
	encoded, err := canonical(payload)
	if err != nil {
		return "", err
	}
	return stable("semantic", "task-create.v1", encoded), nil
}

func compact(doc document) document {
	result := maps.Clone(doc)
	maps.DeleteFunc(result, func(_ string, v any) bool { return v == nil })
	return result
}

func proposal(row document, id string) (document, string, error) {
	change := document{"description": row["description"], "due_at": row["due_at"]}
	if oneOf(row["priority"], "high", "medium", "low") {
		change["priority"] = row["priority"]
	}
	task := taskPayload(change, "create")
	ref := evidenceRef(document{"kind": "external", "scope": "canonical", "id": "legacy-staged-" + id})
	meta := compact(document{"category": row["category"], "metadata": row["metadata"], "relevance_score": row["relevance_score"]})
	if task == nil || ref == nil || candidateCompatibility(meta) == nil {
		return nil, "", failure(422, "Staged task cannot be represented canonically")
	}
	delete(task, "due")
	d := document{"subject_kind": "task", "proposed_action": "create", "task_change": task, "capture_confidence": 0.5, "ownership_confidence": 0.5, "goal_id": nil, "workstream_id": nil, "source_surface": "legacy_staged", "compatibility": nil, "evidence_refs": []any{ref}}
	if len(meta) > 0 {
		d["compatibility"] = candidateCompatibility(meta)
	}
	if at, ok := instant(task["due_at"]); ok {
		task["due_at"] = iso(at)
	}
	encoded, err := canonical(d)
	if err != nil {
		return nil, "", err
	}
	if due, ok := row["due_at"].(time.Time); ok {
		task["due_at"] = due
	} else if at, ok := instant(task["due_at"]); ok {
		task["due_at"] = at.UTC()
	}
	d["task_change"] = compact(task)
	d["evidence_refs"] = []any{compact(ref)}
	if len(meta) > 0 {
		d["compatibility"] = compact(candidateCompatibility(meta))
	}
	return compact(d), encoded, nil
}

func (p Promoter) createRow(ctx context.Context, c apix.Call, gen int64, id string, row document) (document, error) {
	return p.materializeRow(ctx, c, gen, id, row, nil)
}

func (p Promoter) materializeRow(ctx context.Context, c apix.Call, gen int64, id string, row document, finish func(*promotionWrite, document) error) (document, error) {
	draft, encoded, err := proposal(row, id)
	if err != nil {
		return nil, err
	}
	identity, err := semantic(object(draft["task_change"]), draft)
	if err != nil {
		return nil, err
	}
	var result document
	defer p.beginCandidateWrite(ctx, c.Tenant())()
	err = p.write(ctx, c, gen, func(w *promotionWrite) error {
		var e error
		result, e = w.create(maps.Clone(draft), "legacy-staged:"+id, encoded, identity, finish)
		return e
	})
	if _, conflict := errors.AsType[stagedtasks.ResolutionConflictError](err); conflict {
		return nil, failure(409, "Staged task Candidate cannot be materialized")
	}
	return result, err
}

func (w *promotionWrite) create(d document, key, encoded, identity string, finish func(*promotionWrite, document) error) (document, error) {
	id, alias := w.id("cand", key), w.id("idem", key)
	signature := w.id("request", encoded)
	previous, err := w.get("candidate_idempotency_aliases", alias)
	if err != nil {
		return nil, err
	}
	conflict := stagedtasks.ResolutionConflictError("idempotency key was already used for a different proposal")
	if previous != nil {
		target, e := w.resolveAlias(previous, signature, conflict)
		if e != nil {
			return nil, e
		}
		return target, w.finishExisting(target, finish)
	}
	existing, err := w.get("candidates", id)
	if err != nil {
		return nil, err
	}
	receipt := document{"candidate_id": id, "account_generation": w.gen, "created_at": w.now, "request_hash": signature}
	if existing != nil {
		generation, _ := storedInt(existing["account_generation"])
		if candidateDocument(existing, generation) == nil {
			return nil, candidateInternalError()
		}
		if existing["idempotency_key"] != alias || generation != w.gen {
			return nil, stagedtasks.ResolutionConflictError("candidate idempotency collision")
		}
		if !sameProposal(existing, d) {
			return nil, conflict
		}
		if e := w.finishExisting(existing, finish); e != nil {
			return nil, e
		}
		return existing, w.set("candidate_idempotency_aliases", alias, receipt)
	}
	return w.createPending(d, id, identity, alias, receipt, finish)
}

func (w *promotionWrite) createPending(d document, id, identity, alias string, receipt document, finish func(*promotionWrite, document) error) (document, error) {
	claim := w.id("pending", identity)
	prior, err := w.duplicate(claim, identity, d)
	if err != nil {
		return nil, err
	}
	keepClaim := terminalReminder(prior, d)
	if prior["candidate_id"] != nil {
		d = prior
		id = stringField(d, "candidate_id")
		receipt["candidate_id"] = id
	} else {
		maps.Copy(d, document{"account_generation": w.gen, "candidate_id": id, "idempotency_key": alias, "status": "pending", "created_at": w.now, "expires_at": w.now.Add(48 * time.Hour)})
	}
	if finish != nil && d["status"] == "pending" {
		if err = finish(w, d); err != nil {
			return nil, err
		}
	}
	if err = w.set("candidates", id, d); err != nil {
		return nil, err
	}
	if err = w.set("candidate_idempotency_aliases", alias, receipt); err != nil {
		return nil, err
	}
	if identity == "" || keepClaim {
		return d, nil
	}
	return d, w.set("candidate_pending_claims", claim, document{"candidate_id": id, "account_generation": w.gen, "semantic_version": "task-create.v1", "last_seen_at": w.now})
}

func (w *promotionWrite) resolveAlias(previous document, signature string, conflict error) (document, error) {
	if previous["request_hash"] != signature || previous["account_generation"] != w.gen {
		return nil, conflict
	}
	target := stringField(previous, "candidate_id")
	if target == "" {
		return nil, stagedtasks.ResolutionConflictError("candidate idempotency alias is malformed")
	}
	existing, e := w.get("candidates", target)
	if e != nil {
		return nil, e
	}
	if existing == nil {
		return nil, stagedtasks.ResolutionConflictError("candidate idempotency alias target is missing")
	}
	generation, _ := storedInt(existing["account_generation"])
	if candidateDocument(existing, generation) == nil {
		return nil, candidateInternalError()
	}
	if generation != w.gen {
		return nil, stagedtasks.ResolutionConflictError("candidate idempotency alias generation mismatch")
	}
	return existing, nil
}

func expired(d document, now time.Time) bool {
	deadline, ok := instant(d["expires_at"])
	if !ok {
		created, _ := instant(d["created_at"])
		deadline = created.Add(48 * time.Hour)
	}
	return !deadline.After(now)
}

func (w *promotionWrite) duplicate(claim, identity string, d document) (document, error) {
	if identity == "" {
		return d, nil
	}
	prior, err := w.get("candidate_pending_claims", claim)
	if err != nil || prior == nil || prior["account_generation"] != w.gen {
		return d, err
	}
	old, err := w.get("candidates", stringField(prior, "candidate_id"))
	if err != nil {
		return d, err
	}
	if candidateDocument(old, w.gen) == nil {
		return d, nil
	}
	if terminalReminder(old, d) {
		// Only supporting evidence and the new alias may change after a decision.
		old["evidence_refs"] = combine(old["evidence_refs"], d["evidence_refs"], false)
		return old, nil
	}
	switch old["status"] {
	case "pending":
		if expired(old, w.now) {
			return d, nil
		}
		merge(old, d)
	case "accepted":
		return w.reuseAccepted(old, d, identity)
	default:
		return d, nil
	}
	return old, nil
}

func terminalReminder(old, proposal document) bool {
	return proposal["reminder_origin"] != nil && oneOf(old["status"], "accepted", "rejected")
}

func (w *promotionWrite) reuseAccepted(old, d document, identity string) (document, error) {
	id := stringField(old, "result_task_id")
	task, e := w.get("action_items", id)
	if e != nil {
		return nil, e
	}
	if !activeTask(task, w.gen) {
		return d, nil
	}
	actual, e := semantic(task, nil)
	if e != nil {
		return nil, e
	}
	if actual != identity {
		return d, nil
	}
	merge(old, d)
	task["updated_at"] = w.now
	for _, key := range []string{"capture_confidence", "ownership_confidence"} {
		task[key] = max(confidence(task, key), confidence(old, key))
	}
	task["provenance"] = combine(task["provenance"], old["evidence_refs"], true)
	strengthen(task, object(old["task_change"]))
	if e = w.set("action_items", id, task); e != nil {
		return nil, e
	}
	return old, nil
}

func activeTask(task document, generation int64) bool {
	fields := rules.Fields(task)
	if task == nil || fields.Deleted() || fields.Hidden() || rules.Truthy(task["completed"]) {
		return false
	}
	if gen, present := task["account_generation"]; present && gen != int64(0) && gen != generation {
		return false
	}
	return task["status"] == nil || task["status"] == "active"
}

func confidence(row document, key string) float64 {
	v, ok := row[key].(float64)
	if !ok {
		n, _ := storedInt(row[key])
		return float64(n)
	}
	return v
}

func strengthen(a, b document) {
	if incoming, ok := b["due_confidence"].(float64); ok {
		switch a["due_confidence"].(type) {
		case float64, int64:
			incoming = max(incoming, confidence(a, "due_confidence"))
		}
		a["due_confidence"] = incoming
	}
	rank := map[string]int{"high": 3, "medium": 2, "low": 1}
	if rank[stringField(b, "priority")] > rank[stringField(a, "priority")] {
		a["priority"] = b["priority"]
	}
}

func merge(old, d document) {
	old["evidence_refs"] = combine(old["evidence_refs"], d["evidence_refs"], false)
	for _, key := range []string{"capture_confidence", "ownership_confidence"} {
		old[key] = max(confidence(old, key), confidence(d, key))
	}
	strengthen(object(old["task_change"]), object(d["task_change"]))
	meta := document{}
	maps.Copy(meta, object(old["compatibility"]))
	maps.Copy(meta, object(d["compatibility"]))
	old["compatibility"] = nil
	if len(meta) > 0 {
		old["compatibility"] = meta
	}
}

func combine(a, b any, provenance bool) []any {
	var out []any
	seen := map[string]bool{}
	for _, list := range []any{a, b} {
		refs, ok := list.([]any)
		if !ok {
			continue
		}
		for _, raw := range refs {
			ref := evidenceRef(raw)
			if ref == nil {
				ref = object(raw)
			}
			if ref != nil {
				ref = compact(ref)
			}
			key, err := canonical(ref)
			if err != nil || seen[key] {
				continue
			}
			seen[key] = true
			out = append(out, ref)
			if !provenance && len(out) == 20 {
				return out
			}
		}
	}
	return out
}

func sameProposal(existing, d document) bool {
	for _, key := range []string{"subject_kind", "proposed_action", "task_id", "task_change", "workstream_proposal", "capture_confidence", "ownership_confidence", "goal_id", "workstream_id", "evidence_refs", "source_surface", "compatibility", "reminder_origin"} {
		a, e := canonical(existing[key])
		b, err := canonical(d[key])
		if e != nil || err != nil || a != b {
			return false
		}
	}
	return true
}

func (w *promotionWrite) finishExisting(d document, finish func(*promotionWrite, document) error) error {
	if finish == nil || d["status"] != "pending" {
		return nil
	}
	if err := finish(w, d); err != nil {
		return err
	}
	return w.set("candidates", stringField(d, "candidate_id"), d)
}
