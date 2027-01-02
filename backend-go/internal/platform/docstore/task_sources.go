package docstore

import (
	"errors"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// SourceRule is the caller's rule for a conversation that no derived record may quote, such as a
// quarantined or withdrawn one. It also judges the recordings behind a card. Fields is every field
// Hidden reads.
type SourceRule struct {
	Fields []string
	Hidden func(row map[string]any) bool
}

// SourceStates tells what the owner may still see of each conversation checked in one snapshot.
// It mirrors deleted_ids (backend/database/conversation_markers.py) and withheld_sources
// (backend/database/conversation_sources.py).
type SourceStates struct {
	marked   map[string]bool // Conversations with a deletion marker: whether a merge left it.
	withheld map[string]bool
	locked   map[string]bool
}

// Removed reports whether id has a deletion marker, one left by a merge included, or cannot name
// a conversation.
func (s SourceStates) Removed(id string) bool {
	_, marked := s.marked[id]
	return marked || !StorableID(id)
}

// Hidden reports whether id may not be quoted: removed other than by a merge, withheld or locked.
func (s SourceStates) Hidden(id string) bool {
	return s.Removed(id) && !s.marked[id] || s.Restricted(id)
}

// Restricted reports whether id is stored but withheld from its owner or locked by the plan.
func (s SourceStates) Restricted(id string) bool { return s.withheld[id] || s.locked[id] }

// SourceStates checks these conversations. Each conversation, recording and marker is read at most
// once per call, however many of ids lead to it. A merge is followed to the conversation that holds
// the words now, and a card made from recordings is checked against them and the cards that share
// their time. A failed read is an error, because a partial answer would show removed text.
func (t TenantReadTx) SourceStates(ids []string, rule SourceRule) (SourceStates, error) {
	s := SourceStates{withheld: map[string]bool{}, locked: map[string]bool{}}
	ids = slices.DeleteFunc(slices.Clone(ids), func(id string) bool { return !StorableID(id) })
	slices.Sort(ids)
	ids = slices.Compact(ids)
	r := newSourceReader(t, rule)
	if err := r.prepare(ids); err != nil {
		return s, errors.Join(ErrDeletionsUnread, err)
	}
	s.marked = r.marked
	for _, id := range ids {
		if s.Removed(id) {
			continue
		}
		card, err := r.card(id)
		if err != nil {
			return s, errors.Join(ErrDeletionsUnread, err)
		}
		s.withheld[id] = !card.visible && !card.absent
		s.locked[id] = card.locked
	}
	return s, nil
}

// TaskSources mirrors task_sources (backend/utils/action_item_visibility.py), in its order. A
// reference that is no text becomes "", which names no conversation.
func TaskSources(row map[string]any) []string {
	var ids []string
	for _, field := range []string{"conversation_id", "source_conversation_id"} {
		if raw := row[field]; raw != nil {
			id, ok := raw.(string)
			if !ok {
				id = ""
			}
			ids = append(ids, id)
		}
	}
	for _, field := range []string{"provenance", "evidence_refs"} {
		refs, ok := row[field].([]any)
		if !ok {
			continue
		}
		for _, ref := range refs {
			if id, ok := conversationRef(ref); ok {
				ids = append(ids, id)
			}
		}
	}
	return ids
}

func conversationRef(raw any) (string, bool) {
	ref, ok := raw.(map[string]any)
	if !ok || ref["kind"] != "conversation" {
		return "", false
	}
	id, ok := ref["id"].(string)
	return id, ok
}

// Shown mirrors task_visible: no source, or one that is not removed or that a merge kept.
func (s SourceStates) Shown(sources []string) bool {
	return len(sources) == 0 || slices.ContainsFunc(sources, func(id string) bool { return !s.Removed(id) || s.marked[id] })
}

// OwnerTask mirrors visible_projection for one stored task: the row its owner may see, or false.
// A task from a locked conversation stays, marked as locked. The result never shares an edited
// field with row.
func (s SourceStates) OwnerTask(row map[string]any) (map[string]any, bool) {
	sources := TaskSources(row)
	own, linked := row["conversation_id"].(string)
	linked = linked && own != ""
	if row["conversation_id"] != nil && s.Removed(own) || !s.Shown(sources) {
		return nil, false
	}
	switch {
	case linked && s.withheld[own]:
		return nil, false
	case linked:
	case pyvalue.Truthy(row["candidate_id"]):
		// Its first conversation is the source of the quote.
		if len(sources) > 0 && s.Restricted(sources[0]) {
			return nil, false
		}
	case slices.ContainsFunc(sources, s.Restricted):
		return nil, false
	}
	if !slices.ContainsFunc(sources, s.Hidden) {
		return row, true
	}
	row = maps.Clone(row)
	if s.locked[own] {
		row["is_locked"] = true
	}
	if id, ok := row["source_conversation_id"].(string); ok && s.Hidden(id) {
		delete(row, "source_conversation_id")
	}
	for _, field := range []string{"provenance", "evidence_refs"} {
		if refs, ok := row[field].([]any); ok {
			row[field] = slices.DeleteFunc(slices.Clone(refs), func(ref any) bool {
				id, named := conversationRef(ref)
				return named && s.Hidden(id)
			})
		}
	}
	return row, true
}

// LockedPreview mirrors the paywall text of a locked task: at most 70 characters of it.
func LockedPreview(description string) string {
	if text := []rune(description); len(text) > 70 {
		return string(text[:70]) + "..."
	}
	return description
}
