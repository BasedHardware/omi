package usercontentstore

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// RecapTime accepts both Firestore timestamps and the ISO strings written by
// the recap window producer. Legacy dates without an offset are UTC.
func RecapTime(value any) (time.Time, bool) {
	return pyvalue.Timestamp(value)
}

// MCPRecap projects a read-masked recap. Memory fields require both the
// credential's scope and its current persisted grant, including on legacy rows.
func MCPRecap(raw map[string]any, memories bool) (map[string]any, bool) {
	row, ok := mcpRecap.project(raw)
	if !ok {
		return nil, false
	}
	delete(row, "visibility")
	stats, valid := row["stats"].(record)
	if !valid || stats == nil {
		stats = record{}
		row["stats"] = stats
	}
	if !memories {
		for _, key := range []string{"memories_learned", "memories_learned_count", "memories_learned_coverage"} {
			delete(row, key)
		}
		delete(stats, "memories_learned_count")
		delete(stats, "memories_created")
	} else {
		learned, valid := row["memories_learned"].([]record)
		if !valid {
			return nil, false
		}
		row["memories_learned_count"] = len(learned)
		if row["memories_learned_coverage"] == nil {
			row["memories_learned_coverage"] = "not_recorded_by_legacy_producer; creations_not_reconstructed"
			if _, found := raw["memories_learned"]; found {
				row["memories_learned_coverage"] = "legacy_review_selection; coverage_unknown; not all stored memories"
			}
		}
		stats["memories_learned_count"] = len(learned)
		stats["stored_memories_created"] = stats["memories_created"]
		stats["fetchable_memories_created"] = nil
		stats["fetchable_memory_count_status"] = "not_measured; storage total is not a visible-memory count"
		stats["memory_count_basis"] = "storage_created_in_window; may include memories ineligible for review"
	}
	return row, true
}
