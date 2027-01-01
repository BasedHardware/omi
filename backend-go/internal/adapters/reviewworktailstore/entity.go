package reviewworktailstore

import (
	"cmp"
	"context"
	"errors"
	"slices"
	"strings"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/graphrefs"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

func (s *Store) entity(ctx context.Context, c apix.Call, q request) (doc, error) {
	out, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		if err := t.control(q); err != nil {
			return nil, err
		}
		if q.Op == api.Entities {
			return t.entities(q.ID)
		}
		node := t.node(q.ID)
		if node == nil {
			return nil, api.Missing("Entity not found")
		}
		if q.Op == api.Correct {
			return node, nil
		}
		return t.page(node), nil
	})
	if err != nil || q.Op == api.Entities {
		return out, err
	}
	id := str(out["entity_id"])
	if q.Op == api.Correct {
		err = s.effects.Correct(ctx, c, id, strings.TrimSpace(str(q.Body["text"])), c.Operation("entity_correction"))
		return doc{}, err
	}
	facts, err := s.sources.Facts(ctx, c, id)
	if err != nil {
		return nil, err
	}
	if facts.Facts != nil {
		out["facts"] = facts.Facts
	}
	if out["type"] == "project" && facts.Decisions != nil {
		out["decisions"] = facts.Decisions
	}
	return out, nil
}

func (t *transaction) citations() *graphrefs.Batch {
	t.graph.Many = func(collection string, ids []string) ([]docstore.Snapshot, error) {
		if t.graphReads+len(ids) > 768 {
			return nil, graphrefs.ErrBudget
		}
		t.graphReads += len(ids)
		return t.tx.GetMany(collection, ids)
	}
	return &t.graph
}

func (t *transaction) supported(row doc) bool {
	live, err := t.citations().Supported(row)
	if !errors.Is(err, graphrefs.ErrBudget) {
		t.fail(err)
	}
	return live && err == nil
}

func (t *transaction) node(id string) doc {
	if id == "" || strings.Contains(id, "/") {
		return nil
	}
	n := t.get("knowledge_nodes", id)
	for count := 0; str(n["redirect_entity_id"]) != ""; count++ {
		if count >= 8 {
			t.fail(api.Conflict("Entity redirect cycle"))
			return nil
		}
		id = str(n["redirect_entity_id"])
		n = t.get("knowledge_nodes", id)
	}
	ref := pick(n, "organization_id conversation_ids")
	ref["entity_id"] = id
	if pid, ok := strings.CutPrefix(id, "person:"); ok {
		p := t.get("people", pid)
		if hidden(p) || p["is_dismissed"] == true {
			return nil
		}
		ref["type"], ref["name"], ref["subtitle"] = "person", p["name"], cmp.Or(str(p["subtitle"]), str(p["role"]))
		if p["organization_id"] != nil {
			ref["organization_id"] = p["organization_id"]
		}
		return ref
	}
	if w := t.get("workstreams", id); w != nil && w["status"] != "deleted" && w["status"] != "cancelled" {
		if num(w["account_generation"]) != t.generation {
			return nil
		}
		ref["type"], ref["name"], ref["subtitle"] = "project", w["title"], w["objective"]
		return ref
	}
	if n["node_type"] == "organization" && t.supported(n) {
		ref["type"], ref["name"] = "organization", cmp.Or(str(n["label"]), id)
		return ref
	}
	return nil
}

func entityRef(n doc) doc { return pick(n, "entity_id type name") }

func (t *transaction) entities(id string) (doc, error) {
	conv := t.get("conversations", id)
	if hidden(conv) || conv["is_locked"] == true {
		return nil, api.Missing("Conversation not found")
	}
	ids := slices.Clone(array(conv["entity_ids"]))
	lines, err := transcriptparts.ReadSegments(t.tx, t.codec, t.owner, id, conv)
	if err != nil {
		return nil, &apix.Error{Status: 503, Reason: "tail_busy", Detail: "Transcript unavailable"}
	}
	for _, seg := range lines {
		if pid := str(obj(seg)["person_id"]); pid != "" {
			ids = append(ids, "person:"+pid)
		}
	}
	ids = append(ids, conv["workstream_id"])
	var orgs []doc
	for _, r := range t.scan("knowledge_nodes") {
		if slices.Contains(array(r.Fields["conversation_ids"]), any(id)) {
			ids = append(ids, rowID(r))
		}
		if r.Fields["node_type"] == "organization" && slices.Contains(ids, any(rowID(r))) && len(orgs) < 100 {
			orgs = append(orgs, r.Fields)
		}
	}
	if e := t.citations().Prepare(orgs); e != nil && !errors.Is(e, graphrefs.ErrBudget) {
		return nil, e
	}
	return t.entityRefs(ids), nil
}

func (t *transaction) entityRefs(ids []any) doc {
	seen := map[string]bool{}
	refs := []doc{}
	for _, v := range ids {
		if seen[str(v)] || len(seen) >= 100 {
			continue
		}
		n := t.node(str(v))
		if n == nil || seen[str(n["entity_id"])] {
			continue
		}
		refs = append(refs, entityRef(n))
		seen[str(n["entity_id"])] = true
	}
	slices.SortFunc(refs, func(a, b doc) int {
		if (a["type"] == "person") != (b["type"] == "person") {
			if a["type"] == "person" {
				return 1
			}
			return -1
		}
		return cmp.Or(cmp.Compare(strings.ToLower(str(a["name"])), strings.ToLower(str(b["name"]))), cmp.Compare(str(a["entity_id"]), str(b["entity_id"])))
	})
	return doc{"entities": refs[:min(4, len(refs))]}
}

func (t *transaction) page(n doc) doc {
	id := str(n["entity_id"])
	cache := t.get("entity_pages", id)
	out := pick(n, "entity_id type name subtitle")
	out["summary"], out["summary_updated_at"] = t.open(cache["summary"]), cache["updated_at"]
	out["facts"], out["decisions"] = []doc{}, []doc{}
	t.related(id, n, out)
	tasks := []doc{}
	if n["type"] == "project" {
		for _, r := range t.matching("action_items", "workstream_id", id, 0) {
			d := r.Fields
			if d["workstream_id"] == id && d["completed"] != true && !hidden(d) && t.current(d) && len(tasks) < 30 {
				task := pick(d, "description due_at owner_label waiting_on")
				task["task_id"] = rowID(r)
				tasks = append(tasks, task)
			}
		}
	}
	out["open_tasks"] = tasks
	recent := []doc{}
	for _, v := range array(n["conversation_ids"]) {
		d := t.get("conversations", str(v))
		if hidden(d) || d["is_locked"] == true || d["started_at"] == nil {
			continue
		}
		recent = append(recent, doc{"conversation_id": v, "title": cmp.Or(str(d["user_title"]), str(obj(d["structured"])["title"])), "started_at": d["started_at"], "duration_seconds": max(0, int(stamp(d["finished_at"]).Sub(stamp(d["started_at"])).Seconds()))})
	}
	slices.SortFunc(recent, func(a, b doc) int { return stamp(b["started_at"]).Compare(stamp(a["started_at"])) })
	out["recent_conversations"] = recent[:min(10, len(recent))]
	for _, o := range t.proposals(false, false) {
		pair := obj(o.Item["same_person"])
		if (obj(pair["left"])["entity_id"] == id || obj(pair["right"])["entity_id"] == id) && t.offer(o) {
			out["pending_question"] = o.Item
			break
		}
	}
	return out
}

func (t *transaction) related(id string, n, out doc) {
	people, projects := []doc{}, []doc{}
	if org := t.node(str(n["organization_id"])); org != nil {
		out["organization"] = entityRef(org)
	}
	seen := map[string]bool{}
	include := func(key string) bool { return !seen[key] && (len(people) < 30 || !strings.HasPrefix(key, "person:")) }
	err := t.citations().Related(t.scan("knowledge_edges"), []string{id}, include, func(target string, fields doc) error {
		if !t.supported(fields) {
			return t.err
		}
		ref := entityRef(t.node(target))
		key := str(ref["entity_id"])
		if key == "" || key == id || seen[key] {
			return nil
		}
		seen[key] = true
		if ref["type"] == "person" && len(people) < 30 {
			people = append(people, ref)
		}
		if ref["type"] == "project" && len(projects) < 30 {
			projects = append(projects, ref)
		}
		if ref["type"] == "organization" && out["organization"] == nil {
			out["organization"] = ref
		}
		return t.err
	})
	if !errors.Is(err, graphrefs.ErrBudget) {
		t.fail(err)
	}
	out["people"], out["projects"] = people, projects
}
