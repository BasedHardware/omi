package reviewworktailstore

import (
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// named is what one change names. It is the rule of the list of changes (reviewstore) on an opened
// journal row; adapters do not depend on each other.
type named struct {
	conversations, tasks, memories []string
	// shown holds the memories whose words the change shows, as they were stored.
	shown []any
}

func (t *transaction) named(d doc) named {
	hygiene, before := obj(t.open(d["memory_hygiene"])), t.open(d["before"])
	n := named{
		conversations: []string{str(obj(t.open(d["transcript_overlay"]))["conversation_id"])},
		memories:      []string{str(d["active_memory_id"])},
		shown:         slices.AppendSeq(append(slices.Clone(array(before)), before), maps.Values(obj(hygiene["before"]))),
	}
	for _, raw := range array(obj(t.open(d["change"]))["refs"]) {
		n.add(str(obj(raw)["type"]), str(obj(raw)["id"]))
	}
	for _, raw := range array(t.open(d["edits"])) {
		n.add(str(obj(raw)["collection"]), str(obj(raw)["document_id"]))
	}
	for _, raw := range array(obj(hygiene["edit"])["evidence"]) {
		ref, _, _ := strings.Cut(str(raw), "#")
		if id, cited := strings.CutPrefix(ref, "conversations/"); cited {
			n.add("conversation", id)
		}
	}
	for _, raw := range array(d["active_memory_ids"]) {
		n.memories = append(n.memories, str(raw))
	}
	for _, memory := range n.shown {
		n.memories = append(n.memories, str(obj(memory)["memory_id"]))
	}
	n.memories = slices.AppendSeq(n.memories, maps.Keys(obj(hygiene["before"])))
	n.memories = slices.AppendSeq(n.memories, maps.Keys(obj(hygiene["after"])))
	return n
}

func (n *named) add(kind, id string) {
	switch kind {
	case "conversation", "conversations":
		n.conversations = append(n.conversations, id)
	case "task", "action_items":
		n.tasks = append(n.tasks, id)
	}
}

// early reports whether a change shows words of a recording with the pre-pairing mark: it names the
// recording or a task of it, or shows a memory that comes from marked recordings only.
func (t *transaction) early(d doc) bool {
	stored := func(collection, id string) doc {
		if !docstore.StorableID(id) {
			return nil
		}
		return t.get(collection, id)
	}
	marked := func(id string) bool { return playback.Quarantined(stored("conversations", id)) }
	n := t.named(d)
	return slices.ContainsFunc(n.conversations, marked) ||
		slices.ContainsFunc(n.tasks, func(id string) bool {
			task := stored("action_items", id)
			return playback.Quarantined(task) || marked(str(task["conversation_id"]))
		}) ||
		slices.ContainsFunc(n.memories, func(id string) bool { return playback.Withheld(stored("memory_items", id)) }) ||
		slices.ContainsFunc(n.shown, func(memory any) bool {
			from := memorySources(obj(memory))
			return len(from) > 0 && !slices.ContainsFunc(from, func(id string) bool { return !marked(id) })
		})
}

func memorySources(memory doc) []string {
	var ids []string
	for _, raw := range array(memory["evidence"]) {
		evidence := obj(raw)
		id := str(evidence["conversation_id"])
		if id == "" && evidence["source_type"] == "conversation" {
			id = str(evidence["source_id"])
		}
		if docstore.StorableID(id) {
			ids = append(ids, id)
		}
	}
	return ids
}
