package main

import (
	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func pollSources(tx *docstore.Tx, uid string, jobs []map[string]any, result *synchttp.Result) (bool, error) {
	var generation any
	if len(jobs) > 0 {
		generation = jobs[0]["privacy_generation"]
	}
	user, err := heldwire.User(tx, uid, generation)
	if err != nil {
		return false, err
	}
	sources := map[string]bool{}
	for _, job := range jobs {
		for _, key := range []string{"conversation_id", "capture_source_conversation_id"} {
			if id, ok := job[key].(string); ok && id != "" {
				sources[id] = true
			}
		}
	}
	for _, id := range result.New {
		sources[id] = true
	}
	for _, id := range result.Updated {
		sources[id] = true
	}
	deleted := false
	for id := range sources {
		gone, err := heldwire.Deleted(tx, uid, id, user)
		if err != nil {
			return false, err
		}
		deleted = deleted || gone
	}
	return deleted, nil
}
