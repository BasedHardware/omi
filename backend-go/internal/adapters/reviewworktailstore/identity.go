package reviewworktailstore

import (
	"cmp"
	"slices"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
)

func (t *transaction) blocked(id string) bool {
	claim := t.get("candidate_resolution_claims", id)
	return claim["status"] == "active" && (claim["phase"] == "mutation_started" || stamp(claim["lease_expires_at"]).After(t.now))
}

func (t *transaction) linked(id string) (doc, error) {
	task := t.get("action_items", id)
	if cid := str(task["candidate_id"]); cid != "" {
		d := t.get("candidates", cid)
		if d["status"] == "accepted" && d["result_task_id"] == id && num(d["account_generation"]) == t.generation {
			return d, nil
		}
	}
	return nil, api.Conflict("Linked task is unavailable; refresh the conversation")
}

// Ignore annotation strength, evidence order and priority for exact pending identity.
func semantic(d doc) string {
	change := obj(d["task_change"])
	text := strings.TrimSpace(str(change["description"]))
	text = strings.TrimSuffix(strings.TrimPrefix(text, "[screen] "), " [screen]")
	due := ""
	if instant := stamp(change["due_at"]); !instant.IsZero() {
		due = instant.UTC().Format("2006-01-02T15:04:05.999999+00:00")
	}
	fields := doc{"description": strings.ToLower(strings.TrimSpace(text)), "owner": cmp.Or(str(change["owner"]), "unknown"), "due_at": due, "goal_id": str(d["goal_id"]), "workstream_id": str(d["workstream_id"]), "recurrence_rule": str(change["recurrence_rule"]), "recurrence_parent_id": str(change["recurrence_parent_id"])}
	var identity any = fields
	if d["reminder_origin"] != nil {
		ids := []string{}
		for _, raw := range array(d["evidence_refs"]) {
			if e := obj(raw); e["kind"] == "conversation" {
				ids = append(ids, str(e["id"]))
			}
		}
		slices.Sort(ids)
		var precision any
		if value := obj(change["due"]); value != nil {
			var expression any
			if value["kind"] == "unresolved" {
				expression = value["expression"]
			}
			precision = []any{value["kind"], value["date"], value["timezone"], expression}
		}
		identity = []any{fields, ids, precision}
	}
	return "semantic_" + hash("task-create.v1\x1f" + canonicalJSON(identity))[:32]
}

func (t *transaction) reusable(d, proposal doc) bool {
	if d == nil || num(d["account_generation"]) != t.generation {
		return false
	}
	if d["status"] == "pending" {
		return !lapsed(d, t.now)
	}
	if proposal["reminder_origin"] != nil && (d["status"] == "rejected" || d["status"] == "accepted") {
		return true
	}
	if d["status"] != "accepted" || str(d["result_task_id"]) == "" {
		return false
	}
	task := t.get("action_items", str(d["result_task_id"]))
	return !hidden(task) && t.current(task) && task["completed"] != true && task["status"] == "active" && semantic(doc{"task_change": task, "goal_id": task["goal_id"], "workstream_id": task["workstream_id"]}) == semantic(proposal)
}

func lapsed(d doc, now time.Time) bool {
	expiry := stamp(d["expires_at"])
	if expiry.IsZero() {
		if created := stamp(d["created_at"]); !created.IsZero() {
			expiry = created.Add(48 * time.Hour)
		}
	}
	return !expiry.IsZero() && !expiry.After(now)
}

func mergeEvidence(d, p doc) {
	refs := []any{}
	seen := map[string]bool{}
	for _, source := range []doc{d, p} {
		for _, ref := range array(source["evidence_refs"]) {
			key := digest(ref)
			if !seen[key] && len(refs) < 20 {
				refs = append(refs, ref)
				seen[key] = true
			}
		}
	}
	d["evidence_refs"] = refs
	if d["status"] != "pending" {
		return
	}
	if compat := obj(p["compatibility"]); compat != nil {
		meta := pick(obj(d["compatibility"]), "metadata category relevance_score")
		for k, v := range compat {
			if v != nil {
				meta[k] = v
			}
		}
		d["compatibility"] = meta
	}
	mergeStrength(d, p)
}

func mergeStrength(d, p doc) {
	rank := map[string]int{"high": 3, "medium": 2, "low": 1}
	a, b := obj(d["task_change"]), obj(p["task_change"])
	if a != nil && rank[str(b["priority"])] > rank[str(a["priority"])] {
		a["priority"] = b["priority"]
	}
	for _, field := range []string{"ownership_confidence", "capture_confidence"} {
		v, ok := p[field].(float64)
		prior, valid := d[field].(float64)
		if ok && (!valid || v > prior) {
			d[field] = v
		}
	}
}
