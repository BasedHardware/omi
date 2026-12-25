package reviewworktailstore

import (
	"cmp"
	"context"
	"slices"
	"strings"
	"unicode/utf8"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Staged resolves legacy rows through the same authority as candidate acceptance.
func (s *Store) Staged(ctx context.Context, c apix.Call, q api.Request) (api.Document, error) {
	return s.mutate(ctx, c, q, func(t *transaction) (doc, error) {
		if q.Op == api.Stage {
			return t.stage(q)
		}
		if q.Op == api.Scores {
			return t.scores(q.Body)
		}
		if q.Op == api.Clear || q.Op == api.Promote {
			return t.allStaged(q.Op)
		}
		d, err := t.byID(q.ID)
		if err != nil {
			return nil, err
		}
		if q.Op == api.Delete {
			t.reject(d, "legacy_delete")
			t.retire(d)
			return doc{"status": "ok"}, nil
		}
		return t.promote(d)
	})
}

func legacyIDs(d doc) []string {
	var ids []string
	for _, v := range array(d["evidence_refs"]) {
		e := obj(v)
		if id, ok := strings.CutPrefix(str(e["id"]), "legacy-staged-"); ok && id != "" && e["kind"] == "external" {
			ids = append(ids, id)
		}
	}
	return ids
}

func (t *transaction) compatible(d doc) bool {
	return d["subject_kind"] == "task" && d["proposed_action"] == "create" && num(d["account_generation"]) == t.generation && (d["source_surface"] == "legacy_staged" || len(legacyIDs(d)) > 0)
}

func stagedView(d doc) doc {
	change := obj(d["task_change"])
	meta := obj(d["compatibility"])
	updated := d["resolved_at"]
	if updated == nil {
		updated = d["created_at"]
	}
	return doc{"id": d["candidate_id"], "description": change["description"], "source": d["source_surface"], "created_at": d["created_at"], "updated_at": updated, "completed": d["status"] != "pending", "priority": change["priority"], "due_at": change["due_at"], "metadata": meta["metadata"], "category": meta["category"], "relevance_score": meta["relevance_score"]}
}

func (t *transaction) materialize(id string, row doc) (doc, error) {
	if n := utf8.RuneCountInString(str(row["description"])); n < 1 || n > 4096 || len(id) > 114 {
		return nil, &apix.Error{Status: 422, Reason: apix.ReasonInvalidRequest, Detail: "Staged task cannot be represented canonically"}
	}
	return t.create(proposalFor(row, "legacy_staged", "external", "legacy-staged-"+id), "legacy-staged:"+id)
}

func (t *transaction) byID(id string) (doc, error) {
	if d := t.get("candidates", id); t.compatible(d) {
		return d, nil
	}
	row := t.get("staged_tasks", id)
	if row == nil || row["completed"] == true {
		return doc{}, nil
	}
	return t.materialize(id, row)
}

func (t *transaction) scores(d doc) (doc, error) {
	for _, v := range array(d["scores"]) {
		entry := obj(v)
		candidate, err := t.byID(str(entry["id"]))
		if err != nil {
			return nil, err
		}
		if candidate["status"] != "pending" {
			continue
		}
		meta := obj(candidate["compatibility"])
		if meta == nil {
			meta = doc{}
		}
		meta["relevance_score"] = num(entry["relevance_score"])
		candidate["compatibility"] = meta
		t.put(candidate, "candidates", str(candidate["candidate_id"]))
	}
	return doc{"status": "ok"}, nil
}

func (t *transaction) reject(d doc, reason string) {
	if d["status"] != "pending" {
		return
	}
	if t.blocked(str(d["candidate_id"])) {
		t.fail(api.Conflict("Candidate resolution in progress"))
		return
	}
	d["status"], d["resolution_reason"], d["resolved_at"] = "rejected", reason, t.now
	t.put(d, "candidates", str(d["candidate_id"]))
}

func (t *transaction) retire(d doc) {
	for _, id := range legacyIDs(d) {
		t.put(nil, "staged_tasks", id)
	}
}

func (t *transaction) promote(d doc) (doc, error) {
	if d["status"] != "pending" && d["status"] != "accepted" {
		return nil, api.Missing("Staged task not found or already promoted")
	}
	receipt, err := t.accept(d, nil)
	if err != nil {
		return nil, err
	}
	task := t.get("action_items", str(receipt["task_id"]))
	if hidden(task) || !t.current(task) {
		return nil, api.Missing("Promoted task not found")
	}
	t.retire(d)
	return doc{"promoted": true, "reason": nil, "promoted_task": taskView(task)}, nil
}

func (t *transaction) allStaged(op api.Operation) (doc, error) {
	represented := map[string]doc{}
	counted := map[string]bool{}
	items := t.collect(op, represented, counted)
	for _, r := range t.scan("staged_tasks") {
		if r.Fields["completed"] == true {
			continue
		}
		id := rowID(r)
		candidate := represented[id]
		if candidate == nil {
			if op == api.Promote {
				r.Fields["id"] = id
				items = append(items, r.Fields)
				continue
			}
			var err error
			candidate, err = t.materialize(id, r.Fields)
			if err != nil {
				return nil, err
			}
			t.reject(candidate, "legacy_clear")
		}
		if op == api.Clear {
			counted[str(candidate["candidate_id"])] = true
			t.put(nil, "staged_tasks", id)
		}
	}
	if op == api.Clear {
		return doc{"status": "ok", "deleted_count": len(counted)}, nil
	}
	if len(items) == 0 {
		return doc{"promoted": false, "promoted_task": nil, "reason": "No staged tasks available"}, nil
	}
	slices.SortFunc(items, func(a, b doc) int {
		return cmp.Or(cmp.Compare(score(a), score(b)), stamp(b["created_at"]).Compare(stamp(a["created_at"])), cmp.Compare(str(a["id"]), str(b["id"])))
	})
	d, err := t.byID(str(items[0]["id"]))
	if err != nil {
		return nil, err
	}
	return t.promote(d)
}

func score(d doc) int64 {
	if d["relevance_score"] == nil {
		return 1001
	}
	return num(d["relevance_score"])
}

func (t *transaction) stage(q request) (doc, error) {
	d := pick(q.Body, "description due_at source priority metadata category relevance_score")
	for _, k := range []string{"due_at", "source", "priority", "metadata", "category", "relevance_score"} {
		if d[k] == nil {
			d[k] = nil
		}
	}
	d["description"] = strings.TrimSpace(str(d["description"]))
	record, err := t.materialize("compat-"+digest(d)[:24], q.Body)
	if err != nil {
		return nil, err
	}
	return stagedView(record), nil
}

func (t *transaction) collect(op api.Operation, represented map[string]doc, counted map[string]bool) []doc {
	items := []doc{}
	for _, r := range t.scan("candidates") {
		d := r.Fields
		if !t.compatible(d) {
			continue
		}
		for _, id := range legacyIDs(d) {
			represented[id] = d
		}
		if d["status"] != "pending" {
			continue
		}
		items = append(items, stagedView(d))
		if op == api.Clear {
			t.reject(d, "legacy_clear")
			counted[rowID(r)] = true
		}
	}
	return items
}
