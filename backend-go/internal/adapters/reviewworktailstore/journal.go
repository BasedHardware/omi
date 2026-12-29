package reviewworktailstore

import (
	"context"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/playback"

	api "github.com/BasedHardware/omi/backend-go/internal/api/reviewworktail"
)

// Reversal delegates specialized journals to the ledger that owns their writes.
// That ledger must recheck the owner, window and current version atomically.
type Reversal struct {
	ChangeID, Kind string
	Undo           bool
}

func (s *Store) reverse(ctx context.Context, c apix.Call, q request) (doc, error) {
	var specialized string
	out, err := s.run(ctx, c, func(t *transaction) (doc, error) {
		specialized = ""
		return t.change(q.ID, q.Op == api.Undo, &specialized)
	})
	if err != nil || specialized == "" {
		return out, err
	}
	return s.sources.ReverseJournal(ctx, c, Reversal{q.ID, specialized, q.Op == api.Undo})
}

func (t *transaction) change(id string, undo bool, specialized *string) (doc, error) {
	d := t.get("review_changes", hash(id))
	if d == nil || stamp(d["created_at"]).Before(t.now.AddDate(0, 0, -30)) {
		return nil, api.Missing("Change is outside the 30-day undo window")
	}
	change := obj(t.open(d["change"]))
	if change == nil || change["change_id"] != id {
		return nil, api.Conflict("Invalid journal")
	}
	// Before the settled answer, which holds the text of the change.
	if t.early(d) {
		return nil, api.Conflict("Edit target no longer available")
	}
	if change["undone"] == undo {
		return change, nil
	}
	for _, kind := range []string{"memory_hygiene", "transcript_overlay", "memory_merge", "memory_edit", "entity_merge"} {
		if d[kind] != nil && d[kind] != false {
			*specialized = kind
			return doc{}, nil
		}
	}
	for path, g := range obj(d["generation_fences"]) {
		col, key, _ := strings.Cut(path, "/")
		if num(t.get(col, key)["account_generation"]) != num(g) {
			return nil, api.Conflict("Cleanup account generation changed")
		}
	}
	expected, dest := "after", "before"
	if !undo {
		expected, dest = dest, expected
	}
	for _, raw := range array(t.open(d["edits"])) {
		if err := t.restore(d, obj(raw), expected, dest); err != nil {
			return nil, err
		}
	}
	change["undone"] = undo
	d["change"] = t.seal(change)
	t.put(d, "review_changes", hash(id))
	if key := str(d["edit_key"]); undo && key != "" {
		t.put(doc{"edit_key": key, "change_id": id, "created_at": t.now}, "review_do_not_redo", hash(key))
	}
	return change, nil
}

func fieldState(d doc, name string) doc {
	for part := range strings.SplitSeq(name, ".") {
		v, ok := d[part]
		if !ok {
			return doc{"present": false}
		}
		if !strings.Contains(name, ".") {
			return doc{"present": true, "value": v}
		}
		d = obj(v)
		_, name, _ = strings.Cut(name, ".")
	}
	return doc{"present": false}
}

func (t *transaction) restore(journal, edit doc, expected, dest string) error {
	col, id := str(edit["collection"]), str(edit["document_id"])
	allowed := map[string]string{
		"people":          "name aliases organization subtitle is_dismissed dismissed_at updated_at",
		"knowledge_nodes": "label label_lower aliases aliases_lower merged_entity_ids redirect_entity_id",
		"conversations":   "structured.title structured.overview structured.sections structured.note_claims user_title dream_duplicate_of dream_duplicate language manual_speaker_assignments",
		"entity_pages":    "summary updated_at",
		"action_items":    "status completed completed_at deleted superseded_by updated_at",
	}
	d := t.get(col, id)
	if d == nil || allowed[col] == "" || playback.Quarantined(d) {
		return api.Conflict("Edit target no longer available")
	}
	exact, err := checkFences(journal, d, col, id, expected)
	if err != nil {
		return err
	}
	if !exact && (hidden(d) || d["is_dismissed"] == true) {
		return api.Conflict("Edit target no longer available")
	}
	for k, v := range obj(edit[expected]) {
		if digest(fieldState(d, k)) != digest(v) {
			return api.Conflict("Target has a newer edit")
		}
	}
	for k, v := range obj(edit[dest]) {
		if !slices.Contains(strings.Fields(allowed[col]), k) || obj(edit[expected])[k] == nil {
			return api.Conflict("Invalid journal field")
		}
		setField(d, k, obj(v))
	}
	t.put(d, col, id)
	return nil
}

func setField(d doc, k string, state doc) {
	if parent, child, ok := strings.Cut(k, "."); ok {
		if obj(d[parent]) == nil {
			d[parent] = doc{}
		}
		d = obj(d[parent])
		k = child
	}
	if state["present"] == true {
		d[k] = state["value"]
	} else {
		delete(d, k)
	}
}

func checkFences(journal, d doc, col, id, expected string) (bool, error) {
	exact := false
	for _, raw := range array(journal["reversal_fences"]) {
		f := obj(raw)
		if f["collection"] != col || f["document_id"] != id {
			continue
		}
		var observed any = digest(d)
		if fields := array(f["fields"]); fields != nil {
			states := doc{}
			for _, k := range fields {
				states[str(k)] = fieldState(d, str(k))
			}
			observed = states
		}
		if digest(observed) != digest(f[expected]) {
			return false, api.Conflict("Cleanup row has a newer edit")
		}
		exact = true
	}
	return exact, nil
}
