package reviewworktailstore

import (
	"cmp"
	"context"
	"encoding/json"
	"maps"
	"slices"
	"strings"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Review offers versioned questions and dispatches only committed reservations.
func (s *Store) Review(ctx context.Context, c apix.Call, q api.Request) (api.Document, error) {
	if q.Op == api.Items || q.Op == api.ItemsV2 {
		speakers, err := s.sources.Speakers(ctx, c)
		if err != nil {
			return nil, err
		}
		return s.run(ctx, c, func(t *transaction) (doc, error) {
			if err := t.control(q); err != nil {
				return nil, err
			}
			return t.items(speakers, q.Op == api.ItemsV2, s.Dream, q.IncludeTasks), nil
		})
	}
	if q.Op == api.Answer || q.Op == api.AnswerV2 {
		return s.answer(ctx, c, q)
	}
	if q.Op == api.Loop {
		return s.loop(ctx, c, q)
	}
	if q.Op == api.Undo || q.Op == api.Redo {
		return s.reverse(ctx, c, q)
	}
	return s.entity(ctx, c, q)
}

func (t *transaction) seal(v any) doc {
	b, err := json.Marshal(v)
	t.fail(err)
	encrypted, err := t.codec.Seal(t.owner, b)
	t.fail(err)
	return doc{"review_encrypted_v1": encrypted}
}

func (t *transaction) open(v any) any {
	envelope := str(obj(v)["review_encrypted_v1"])
	if envelope == "" {
		return v
	}
	b, err := t.codec.Open(t.owner, envelope)
	t.fail(err)
	var out any
	t.fail(json.Unmarshal(b, &out))
	return dates(out)
}

func dates(v any) any {
	switch d := v.(type) {
	case doc:
		if text := str(d["__review_datetime__"]); text != "" && len(d) == 1 {
			return stamp(text)
		}
		for k, x := range d {
			d[k] = dates(x)
		}
	case []any:
		for i, x := range d {
			d[i] = dates(x)
		}
	}
	return v
}

func (t *transaction) remaining() int64 {
	return max(0, 3-num(t.get("review_attention", t.now.Format(time.DateOnly))["used"]))
}

func (t *transaction) offer(o Offer) bool {
	id := hash(str(o.Item["item_id"]))
	previous := t.get("review_answers", id)
	if previous["state"] == "applying" || previous["version"] == o.Version && (previous["state"] == "answered" || previous["state"] == "uncertain") {
		return false
	}
	t.put(doc{"item": t.seal(o.Item), "source": t.seal(o.Source), "version": o.Version, "state": "offered"}, "review_answers", id)
	return true
}

func (t *transaction) items(speakers []Offer, v2, dream, tasks bool) doc {
	remaining := t.remaining()
	items := []doc{}
	if remaining > 0 {
		offers := slices.Clone(speakers)
		if tasks {
			offers = append(offers, t.taskOffers()...)
		}
		offers = append(offers, t.proposals(v2, dream)...)
		for _, o := range offers {
			if t.offer(o) {
				item := maps.Clone(o.Item)
				if !v2 {
					delete(item, "agent_proposal")
				}
				items = append(items, item)
			}
		}
		slices.SortFunc(items, func(a, b doc) int {
			return cmp.Or(cmp.Compare(rank(b), rank(a)), stamp(a["created_at"]).Compare(stamp(b["created_at"])), cmp.Compare(str(a["item_id"]), str(b["item_id"])))
		})
	}
	return doc{"items": items[:min(int(remaining), len(items))], "remaining_today": remaining}
}

func rank(item doc) int64 {
	if d := obj(item["speaker"]); d != nil {
		return 4 * num(d["affected_conversation_count"])
	}
	if d := obj(item["same_person"]); d != nil {
		return 3 * max(1, num(obj(d["left"])["conversation_count"])+num(obj(d["right"])["conversation_count"]))
	}
	if item["spelling"] != nil {
		return 2
	}
	return 1
}

func (t *transaction) taskOffers() []Offer {
	var offers []Offer
	for _, row := range t.matching("candidates", "status", "pending", 0) {
		d := row.Fields
		if d["status"] != "pending" || d["subject_kind"] != "task" || d["proposed_action"] != "create" || num(d["account_generation"]) != t.generation {
			continue
		}
		if lapsed(d, t.now) {
			continue
		}
		task := pick(obj(d["task_change"]), "description due_at")
		task["candidate_id"], task["workstream_id"] = rowID(row), d["workstream_id"]
		if wid := str(d["workstream_id"]); wid != "" {
			task["workstream_title"] = t.get("workstreams", wid)["title"]
		}
		item := doc{"item_id": "task:" + rowID(row), "kind": "task", "title": "Add this task?", "created_at": d["created_at"], "task": task}
		offers = append(offers, Offer{item, d, digest(d)})
		if len(offers) == 100 {
			break
		}
	}
	return offers
}

func (t *transaction) proposals(v2, dream bool) []Offer {
	var out []Offer
	for _, r := range t.matching("review_proposals", "status", "pending", 0) {
		d := r.Fields
		if d["status"] != "pending" || !dream && d["dream_run_id"] != nil {
			continue
		}
		item := obj(t.open(d["item"]))
		source := obj(t.open(d["source"]))
		if str(item["item_id"]) == "" {
			continue
		}
		if item["kind"] == "agent_proposal" {
			if !v2 || !dream || t.get("review_do_not_redo", hash(str(source["edit_key"]))) != nil {
				continue
			}
		}
		out = append(out, Offer{item, source, str(d["evidence_version"])})
	}
	return out
}

func (s *Store) answer(ctx context.Context, c apix.Call, q request) (doc, error) {
	var decision *Decision
	out, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		decision = nil
		return t.begin(q, s.Dream, &decision)
	})
	if err != nil {
		return nil, err
	}
	if decision == nil {
		if strings.HasPrefix(q.ID, "task:") {
			err = s.invalidate(ctx, c)
		}
		return out, err
	}
	applied, applyErr := s.effects.Resolve(ctx, c, *decision)
	failed := applyErr != nil
	out, err = s.run(ctx, c, func(t *transaction) (doc, error) {
		d := t.get("review_answers", hash(q.ID))
		if d["state"] != "applying" || d["version"] != decision.Version {
			return nil, api.Conflict("Review answer reservation changed")
		}
		if failed {
			d["state"] = "offered"
			day := str(d["day"])
			budget := t.get("review_attention", day)
			t.put(doc{"used": max(0, num(budget["used"])-1)}, "review_attention", day)
			t.put(d, "review_answers", hash(q.ID))
			return doc{}, nil
		}
		return t.finish(q.ID, d, applied, false), nil
	})
	if err != nil {
		return nil, err
	}
	return out, applyErr
}

func (t *transaction) begin(q request, dream bool, decision **Decision) (doc, error) {
	d := t.get("review_answers", hash(q.ID))
	if d == nil {
		return nil, api.Missing("Review item was not offered")
	}
	signature := digest(q.Body)
	if d["state"] == "answered" || d["state"] == "uncertain" {
		if d["answer_hash"] != signature {
			return nil, api.Conflict("Review item already answered")
		}
		return doc{"item_id": q.ID, "applied": d["applied"], "remaining_today": t.remaining()}, nil
	}
	if d["state"] != "offered" {
		return nil, api.Conflict("Review answer is in progress; refresh before retrying")
	}
	remaining := t.remaining()
	if remaining == 0 {
		return nil, api.Conflict("Daily attention budget exhausted")
	}
	item := obj(t.open(d["item"]))
	kind := str(item["kind"])
	if err := checkAnswer(q, item, kind, dream); err != nil {
		return nil, err
	}
	day := t.now.Format(time.DateOnly)
	d["day"], d["answer_hash"], d["state"] = day, signature, "applying"
	t.put(doc{"used": 4 - remaining}, "review_attention", day)
	if q.Body["not_sure"] == true || obj(q.Body["same_person"])["decision"] == "not_sure" {
		return t.finish(q.ID, d, false, true), nil
	}
	source := obj(t.open(d["source"]))
	if kind == "task" {
		if err := t.resolveTask(str(obj(item["task"])["candidate_id"]), source, obj(q.Body["task"])); err != nil {
			return nil, err
		}
		return t.finish(q.ID, d, true, false), nil
	}
	t.put(d, "review_answers", hash(q.ID))
	*decision = &Decision{item, source, q.Body, str(d["version"]), digest([]any{t.owner, q.ID, d["version"], signature})}
	return doc{}, nil
}

func checkAnswer(q request, item doc, kind string, dream bool) error {
	if item["item_id"] != q.ID || !strings.HasPrefix(q.ID, kind+":") || q.Body["not_sure"] != true && q.Body[kind] == nil {
		return api.Conflict("Answer kind does not match item")
	}
	if kind == "agent_proposal" && !dream {
		return api.Conflict("Dream proposals are not available for this account")
	}
	if answer := obj(q.Body["spelling"]); answer != nil {
		value := strings.TrimSpace(str(answer["value"]))
		spelling := obj(item["spelling"])
		if value == "" || spelling["allow_custom"] != true && !slices.Contains(array(spelling["options"]), any(value)) {
			return api.Conflict("Spelling is not an allowed option")
		}
	}
	return nil
}

func (t *transaction) finish(id string, d doc, applied, uncertain bool) doc {
	d["state"], d["applied"] = "answered", applied
	if uncertain {
		d["state"] = "uncertain"
	} else if p := t.get("review_proposals", hash(id)); p != nil && p["evidence_version"] == d["version"] {
		p["status"] = "resolved"
		t.put(p, "review_proposals", hash(id))
	}
	t.put(d, "review_answers", hash(id))
	return doc{"item_id": id, "applied": applied, "remaining_today": t.remaining()}
}

func (t *transaction) resolveTask(id string, source, answer doc) error {
	if err := t.control(request{}); err != nil {
		return err
	}
	d := t.get("candidates", id)
	if num(source["account_generation"]) != t.generation || num(d["account_generation"]) != t.generation || d["status"] != "pending" {
		return api.Conflict("Candidate generation changed")
	}
	if answer["decision"] == "dismiss" {
		t.reject(d, str(answer["dismiss_reason"]))
		return nil
	}
	change := obj(d["task_change"])
	if change == nil {
		return api.Conflict("Candidate changed")
	}
	if answer["edited_description"] != nil {
		change["description"] = answer["edited_description"]
	}
	if due, ok := answer["due_at"]; ok {
		change["due_at"] = due
	}
	if wid, ok := answer["workstream_id"]; ok {
		d["workstream_id"] = wid
	}
	_, err := t.accept(d, nil)
	return err
}
