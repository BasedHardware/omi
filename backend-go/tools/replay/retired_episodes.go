package main

import (
	"maps"
	"strings"
)

// withoutRetiredEpisodes projects the comparison view. Keep the original
// observation for custody, erasure, and Home receipt evidence.
func withoutRetiredEpisodes(run *observation) observation {
	view := *run
	if doc, ok := run.Document.(map[string]any); ok {
		active := maps.Clone(doc)
		delete(active, "episode_id")
		view.Document = active
	}
	view.Derived = make(map[string]any, len(run.Derived))
	for path, raw := range run.Derived {
		parts := strings.Split(path, "/")
		if len(parts) < 4 || parts[0] != "users" {
			view.Derived[path] = raw
			continue
		}
		switch parts[2] {
		case "episodes", "episode_segment_receipts":
			continue
		case "episode_links":
			if len(parts) == 4 && parts[3] != "home_feed_control" {
				if doc, ok := raw.(map[string]any); ok {
					if parts[3] == "recorded_timeline" && len(doc) == 1 {
						if _, ok := integerValue(doc["version"]); ok {
							continue
						}
					}
					active := maps.Clone(doc)
					for _, field := range []string{
						"attach_completed", "attach_finalized", "attach_owner_id", "attach_revision",
						"episode_id", "episode_ids", "updated_at",
					} {
						delete(active, field)
					}
					if len(active) == 0 && len(doc) > 0 {
						continue
					}
					raw = active
				}
			}
		}
		view.Derived[path] = raw
	}
	return view
}

func validateActiveTimestampEvidence(diffs *[]difference, side string, run *observation) {
	view := withoutRetiredEpisodes(run)
	validateTimestampEvidence(diffs, side, &view)
}
