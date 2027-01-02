package docstore

import (
	"errors"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// SourceRule is the caller's rule for a conversation that no derived record may quote, such as a
// quarantined or withdrawn one. Fields is every field Hidden reads.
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

// SourceStates checks these conversations at one marker read and at most one masked document read
// per distinct ID. Only a conversation that was merged into another one costs more: its target is
// checked the same way. A failed read is an error, because a partial answer would show removed text.
func (t TenantReadTx) SourceStates(ids []string, rule SourceRule) (SourceStates, error) {
	s := SourceStates{withheld: map[string]bool{}, locked: map[string]bool{}}
	ids = slices.DeleteFunc(slices.Clone(ids), func(id string) bool { return !StorableID(id) })
	slices.Sort(ids)
	ids = slices.Compact(ids)
	var err error
	if s.marked, err = t.sourceMarkers(ids); err != nil {
		return s, err
	}
	ids = s.unmarked(ids)
	check := sourceCheck{tx: t, rule: rule, seen: map[string]bool{}}
	cards, err := check.cards(ids)
	if err != nil {
		return s, errors.Join(ErrDeletionsUnread, err)
	}
	for _, id := range ids {
		card := cards[id]
		s.withheld[id] = !card.visible && !card.absent
		s.locked[id] = card.locked
	}
	return s, nil
}

func (s SourceStates) unmarked(ids []string) []string {
	return slices.DeleteFunc(ids, func(id string) bool { _, marked := s.marked[id]; return marked })
}

func (t TenantReadTx) sourceMarkers(ids []string) (map[string]bool, error) {
	marked := map[string]bool{}
	for chunk := range slices.Chunk(ids, 100) {
		markers, err := t.GetMany(ConversationTombstones, chunk)
		if err != nil {
			return nil, errors.Join(ErrDeletionsUnread, err)
		}
		for i, marker := range markers {
			if marker.Exists {
				marked[chunk[i]] = keptByMerge(marker.Fields)
			}
		}
	}
	return marked, nil
}

// sourceCard is the state of one conversation without a marker. A record can outlive a
// conversation that left no marker, so an absent one withholds nothing.
type sourceCard struct{ visible, locked, absent bool }

type sourceCheck struct {
	tx   TenantReadTx
	rule SourceRule
	seen map[string]bool // Conversations whose merge was already followed.
}

// cards mirrors _chat_views(derivatives=True) on the stored flags of each conversation.
func (c sourceCheck) cards(ids []string) (map[string]sourceCard, error) {
	rows, err := c.tx.GetMasked("conversations", ids, append(slices.Clone(c.rule.Fields),
		"id", "owner_uid", "deleted", "is_locked", "sync_merged_into", "v3_claims_transferred_to", "deleted_spans", "send_blocked_spans"))
	if err != nil {
		return nil, err
	}
	out := make(map[string]sourceCard, len(ids))
	merged, aliases := map[string]string{}, map[string]string{}
	for i, row := range rows {
		id := ids[i]
		card := sourceCard{absent: !row.Exists, locked: pyvalue.Truthy(row.Fields["is_locked"])}
		if target := row.Fields["sync_merged_into"]; row.Exists && pyvalue.Truthy(target) {
			if into, ok := target.(string); ok && c.redirects(id, into, row.Fields) {
				merged[id] = into
			}
		} else if row.Exists {
			alias, ok := c.direct(id, row.Fields)
			card.visible = ok
			if alias != id {
				aliases[id] = alias
			}
		}
		out[id] = card
	}
	if err := c.hideAliases(out, aliases); err != nil {
		return nil, err
	}
	return out, c.follow(out, merged)
}

func (c sourceCheck) refused(row map[string]any) bool {
	owner, set := row["owner_uid"]
	return set && owner != c.tx.tx.owner || c.rule.Hidden(row) || pyvalue.Truthy(row["v3_claims_transferred_to"]) ||
		pyvalue.Truthy(row["deleted_spans"]) || pyvalue.Truthy(row["send_blocked_spans"])
}

func (c sourceCheck) redirects(id, into string, row map[string]any) bool {
	stored, set := row["id"]
	return StorableID(into) && !c.seen[into] && (!set || stored == id) && !c.refused(row)
}

// direct reports whether a conversation that was not merged away is visible, and its stored ID.
func (c sourceCheck) direct(id string, row map[string]any) (alias string, ok bool) {
	alias = id
	if stored := row["id"]; pyvalue.Truthy(stored) {
		named, text := stored.(string)
		if !text || !StorableID(named) {
			return id, false
		}
		alias = named
	}
	return alias, !pyvalue.Truthy(row["deleted"]) && !c.refused(row)
}

// hideAliases hides conversations that were deleted under the ID stored in them.
func (c sourceCheck) hideAliases(out map[string]sourceCard, aliases map[string]string) error {
	if len(aliases) == 0 {
		return nil
	}
	marked, err := c.tx.sourceMarkers(distinct(aliases))
	if err != nil {
		return err
	}
	for id, alias := range aliases {
		if _, gone := marked[alias]; gone {
			out[id] = sourceCard{locked: out[id].locked}
		}
	}
	return nil
}

// follow gives a merged conversation the state of the one that now holds its words. Unlike a
// released record, a merge target must exist.
func (c sourceCheck) follow(out map[string]sourceCard, merged map[string]string) error {
	if len(merged) == 0 || len(c.seen) >= maxMergeHops {
		return nil
	}
	targets := distinct(merged)
	marked, err := c.tx.sourceMarkers(targets)
	if err != nil {
		return err
	}
	targets = SourceStates{marked: marked}.unmarked(targets)
	next := c
	next.seen = maps.Clone(c.seen)
	for id := range merged {
		next.seen[id] = true
	}
	survivors, err := next.cards(targets)
	if err != nil {
		return err
	}
	for id, target := range merged {
		if card := survivors[target]; card.visible {
			out[id] = sourceCard{visible: true, locked: out[id].locked || card.locked}
		}
	}
	return nil
}

func distinct(ids map[string]string) []string {
	return slices.Compact(slices.Sorted(maps.Values(ids)))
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
