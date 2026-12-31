package reviewstore

import (
	"errors"
	"maps"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// changeMemories lists the stored memories that a change reads or writes, before it and after it.
func changeMemories(row map[string]any) []string {
	cleanup := asObject(row["memory_hygiene"])
	ids := changeItems(row, "memory", "memory_items")
	ids = append(ids, text(asObject(row["memory_edit"])["memory_id"]))
	ids = slices.AppendSeq(ids, maps.Keys(asObject(cleanup["before"])))
	ids = slices.AppendSeq(ids, maps.Keys(asObject(cleanup["after"])))
	for _, value := range append(slices.Clone(list(row["active_memory_ids"])), row["active_memory_id"]) {
		ids = append(ids, text(value))
	}
	for _, memory := range shownMemories(row) {
		ids = append(ids, text(asObject(memory)["memory_id"]))
	}
	return slices.DeleteFunc(ids, func(id string) bool { return !docstore.StorableID(id) })
}

// withoutWithheld drops the changes that name a marked or hidden memory.
func withoutWithheld(tx docstore.TenantReadTx, rows []map[string]any, live map[string]bool) ([]map[string]any, error) {
	var ids, people []string
	for _, row := range rows {
		ids = append(ids, changeMemories(row)...)
		people = append(people, changePeople(row)...)
	}
	fields := append(playback.WithheldReadFields(), "deleted", "is_locked", "user_review", "is_dismissed", "status", "source_state")
	slices.Sort(people)
	people = slices.Compact(people)
	persons, readErr := tx.GetMasked("people", people, fields)
	if readErr != nil {
		return nil, errors.Join(docstore.ErrDeletionsUnread, readErr)
	}
	for i, person := range persons {
		live["person/"+people[i]] = visibleItem(person)
	}
	slices.Sort(ids)
	withheld := map[string]bool{}
	for chunk := range slices.Chunk(slices.Compact(ids), 100) {
		memories, err := tx.GetMasked("memory_items", chunk, fields)
		if err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		for i, memory := range memories {
			withheld[chunk[i]] = playback.Withheld(memory.Fields)
			live["memory/"+chunk[i]] = visibleItem(memory) && (memory.Fields["status"] == nil || memory.Fields["status"] == "active")
		}
	}
	return slices.DeleteFunc(rows, func(row map[string]any) bool {
		return slices.ContainsFunc(changeMemories(row), func(id string) bool { return withheld[id] })
	}), nil
}

func visibleItem(doc docstore.Snapshot) bool {
	f := doc.Fields
	return doc.Exists && !playback.Withheld(f) && !hiddenFact(f) && !hiddenFact(asObject(f["promotion"])) &&
		!truthy(f["deleted"]) && !truthy(f["is_dismissed"]) && f["source_state"] != "deleted" && f["status"] != "deleted" && f["status"] != "cancelled" && f["status"] != "superseded"
}
