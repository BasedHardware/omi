package main

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func pollUser(tx *docstore.Tx, uid string, generation any) (map[string]any, error) {
	user, current, err := pollAccount(tx, uid)
	if err == nil && generation != nil && generation != current {
		return nil, synchttp.ErrPrivacyBlocked
	}
	return user, err
}

func pollAccount(tx *docstore.Tx, uid string) (map[string]any, int64, error) {
	user, err := pollDoc(tx, "users", uid)
	if err != nil {
		return nil, 0, err
	}
	level, set := user["data_protection_level"]
	if user == nil || user["migration_status"] != nil || set && level != "standard" && level != "enhanced" {
		return nil, 0, synchttp.ErrPrivacyBlocked
	}
	auth, err := pollAuthority(tx, uid)
	if err != nil {
		return nil, 0, err
	}
	current, ok := auth["generation"].(int64)
	if (!ok && auth["generation"] != nil) || pollFlag(auth, "blocked") || pollFlag(auth, "purging") {
		return nil, 0, synchttp.ErrPrivacyBlocked
	}
	return user, current, nil
}

func pollFlag(row map[string]any, key string) bool {
	return pollTruthy(row[key])
}

func pollDeleted(tx *docstore.Tx, uid, cid string, user map[string]any) (bool, error) {
	return checkPollChain(tx, uid, cid, user, map[string]bool{})
}

func checkPollChain(tx *docstore.Tx, uid, cid string, user map[string]any, visited map[string]bool) (bool, error) {
	seen := map[string]bool{}
	for {
		visited[cid] = true
		if len(cid) > 256 || len(visited) > 256 {
			return false, synchttp.ErrUnavailable
		}
		if seen[cid] {
			return false, synchttp.ErrPrivacyBlocked
		}
		seen[cid] = true
		deleted, err := pollDoc(tx, "users", uid, "deleted_conversations", cid)
		if err != nil || deleted != nil {
			return deleted != nil, err
		}
		row, err := pollDoc(tx, "users", uid, "conversations", cid)
		if err != nil {
			return false, err
		}
		if len(seen) > 1 && row == nil {
			return false, synchttp.ErrPrivacyBlocked
		}
		if err := pollRecordingPolicy(user, row, len(seen) == 1); err != nil {
			return false, err
		}
		if !pollFlag(row, "deleted") {
			return false, nil
		}
		cid = pollValue[string](row["sync_merged_into"])
		if cid == "" {
			return true, nil
		}
	}
}

func pollRecordingPolicy(user, row map[string]any, direct bool) error {
	if row["record_lane_owner"] != "batch_live_v1" {
		return nil
	}
	enabled, set := user["private_cloud_sync_enabled"]
	if row["private_cloud_sync_enabled"] != true || pollTruthy(row["uses_custom_stt"]) {
		return synchttp.ErrPrivacyBlocked
	}
	if !set || enabled == true {
		return nil
	}
	if direct && enabled == false && !pollTruthy(row["deleted"]) && !pollTruthy(row["discarded"]) && !pollTruthy(row["sync_merged_into"]) {
		return synchttp.ErrSyncDisabled
	}
	return synchttp.ErrPrivacyBlocked
}

func pollSources(tx *docstore.Tx, uid string, jobs []map[string]any, result *synchttp.Result) (bool, error) {
	var generation any
	if len(jobs) > 0 {
		generation = jobs[0]["privacy_generation"]
	}
	user, err := pollUser(tx, uid, generation)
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
		gone, err := pollDeleted(tx, uid, id, user)
		if err != nil {
			return false, err
		}
		deleted = deleted || gone
	}
	return deleted, nil
}
