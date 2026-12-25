package rules

import (
	"maps"
	"slices"
	"strings"
	"unicode/utf8"
)

const assignMaxAncestors = 11

// assignment.py:1055-1080 and merge_ancestry.py:90-221 validate bounded
// lineage before updating any inherited tombstone.
func (s *assignSnapshot) assignAncestorPatches(m assignMatch, canonical string) (map[string]AssignmentRow, error) {
	if !s.Policy.Flatten || len(m.rows) < 2 || assignText(assignObject(m.target.row["smart_merge"]), "role") != "survivor" {
		return map[string]AssignmentRow{}, nil
	}
	roots, err := assignAncestryRoots(m.rows, canonical)
	if err != nil {
		return nil, err
	}
	ancestors := map[string]AssignmentRow{}
	for id := range roots {
		ancestors[id] = s.conversation(id)
	}
	patches := map[string]AssignmentRow{}
	declared := map[string][]string{}
	for id, root := range roots {
		row := ancestors[id]
		children, err := assignValidateAncestor(id, root, canonical, roots, ancestors, s.Policy.FlattenChainRepair)
		if err != nil {
			return nil, err
		}
		declared[id] = children
		if root != canonical || assignText(row, "sync_merged_into") != canonical {
			if assignManagedAncestor(row) {
				return nil, AssignmentError("ancestry_flatten_rejected")
			}
			patches[id] = assignRepointAncestor(row, canonical)
		}
	}
	if assignAncestryCycle(declared) {
		return nil, AssignmentError("ancestry_flatten_rejected")
	}
	return patches, nil
}

func assignAncestryRoots(rows map[string]AssignmentRow, canonical string) (map[string]string, error) {
	roots := map[string]string{}
	for _, id := range slices.Sorted(maps.Keys(rows)) {
		row := rows[id]
		if id != canonical && (!assignAncestorID(id) || len(assignObject(row["smart_merge"])) != 0) {
			return nil, AssignmentError("ancestry_flatten_rejected")
		}
		children, err := assignAncestorIDs(row)
		if err != nil {
			return nil, err
		}
		for _, ancestor := range children {
			if roots[ancestor] != "" || rows[ancestor] != nil || ancestor == canonical {
				return nil, AssignmentError("ancestry_flatten_rejected")
			}
			roots[ancestor] = id
		}
	}
	if len(roots)+len(rows)-1 > assignMaxAncestors {
		return nil, AssignmentError("ancestry_flatten_rejected")
	}
	return roots, nil
}

func assignAncestorIDs(row AssignmentRow) ([]string, error) {
	if row["sync_merged_from"] == nil {
		return nil, nil
	}
	items := assignStrings(row["sync_merged_from"])
	if items == nil || len(items) > assignMaxAncestors {
		return nil, AssignmentError("ancestry_flatten_rejected")
	}
	if raw, ok := row["sync_merged_from"].([]any); ok && len(raw) != len(items) {
		return nil, AssignmentError("ancestry_flatten_rejected")
	}
	items = slices.Clone(items)
	slices.Sort(items)
	items = slices.Compact(items)
	for _, item := range items {
		if !assignAncestorID(item) {
			return nil, AssignmentError("ancestry_flatten_rejected")
		}
	}
	return items, nil
}

func assignAncestorID(id string) bool {
	return id != "" && utf8.RuneCountInString(id) <= 128 && !strings.Contains(id, "/")
}

func assignValidateAncestor(id, root, canonical string, roots map[string]string, ancestors map[string]AssignmentRow,
	chainRepair bool) ([]string, error) {
	row := ancestors[id]
	state := assignObject(row["smart_merge"])
	if row["deleted"] != true || row["discarded"] != true || assignNumber(row, "sync_content_revision") <= 0 ||
		!assignResolvesAncestry(id, root, roots, ancestors, chainRepair) {
		return nil, AssignmentError("ancestry_flatten_rejected")
	}
	if len(state) != 0 && (root != canonical || assignText(state, "role") != "donor" || assignText(state, "survivor_id") != canonical) {
		return nil, AssignmentError("ancestry_flatten_rejected")
	}
	children, err := assignAncestorIDs(row)
	if err != nil {
		return nil, err
	}
	for _, child := range children {
		if roots[child] != root || !assignResolvesAncestry(child, root, roots, ancestors, chainRepair) {
			return nil, AssignmentError("ancestry_flatten_rejected")
		}
	}
	return children, nil
}

func assignResolvesAncestry(id, root string, roots map[string]string, rows map[string]AssignmentRow, repair bool) bool {
	for step := 0; step <= len(roots); step++ {
		target := assignText(rows[id], "sync_merged_into")
		if target == root {
			return true
		}
		if !repair || roots[target] != root {
			return false
		}
		id = target
	}
	return false
}

func assignAncestryCycle(edges map[string][]string) bool {
	seen := map[string]bool{}
	visiting := map[string]bool{}
	for id := range edges {
		if assignAncestryVisit(id, edges, seen, visiting) {
			return true
		}
	}
	return false
}

func assignAncestryVisit(id string, edges map[string][]string, seen, visiting map[string]bool) bool {
	if visiting[id] {
		return true
	}
	if seen[id] {
		return false
	}
	visiting[id] = true
	for _, child := range edges[id] {
		if assignAncestryVisit(child, edges, seen, visiting) {
			return true
		}
	}
	delete(visiting, id)
	seen[id] = true
	return false
}

func assignManagedAncestor(row AssignmentRow) bool {
	return assignAny(row, "sync_relevance_user_kept", "has_photos", "user_title", "starred", "folder_user_set", "is_locked", "capture_group",
		"has_transcript_corrections", "manual_speaker_assignments") ||
		row["visibility"] != nil && row["visibility"] != "private" ||
		assignTruthy(assignObject(row["external_data"])["duplicate_capture_of"])
}

func assignRepointAncestor(row AssignmentRow, canonical string) AssignmentRow {
	revision := int64(assignNumber(row, "sync_content_revision")) + 1
	result := AssignmentRow{"sync_merged_into": canonical, "sync_content_revision": revision}
	if assignNumber(row, "sync_bridge_cleaned_revision") == float64(revision-1) {
		result["sync_bridge_cleaned_revision"] = revision
	}
	return result
}

func assignRetainedWAL(row AssignmentRow) bool {
	return assignAny(row, "wal_duplicate_settled_v1", "wal_duplicate_retained_donors_v1", "wal_duplicate_merge_target_v1",
		"record_wal_original_v1", "record_wal_projected_original_ids_v1")
}
