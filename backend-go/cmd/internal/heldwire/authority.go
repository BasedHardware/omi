// Package heldwire connects held recording reads and transcript settlement to the sync stores.
package heldwire

import (
	"context"
	"crypto/sha256"
	"encoding/binary"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// User checks the current privacy generation when a job supplied one.
func User(tx *docstore.Tx, uid string, generation any) (map[string]any, error) {
	user, current, err := pollAccount(tx, uid)
	if err == nil && generation != nil && generation != current {
		return nil, synchttp.ErrPrivacyBlocked
	}
	return user, err
}

func pollAccount(tx *docstore.Tx, uid string) (map[string]any, int64, error) {
	user, err := Doc(tx, "users", uid)
	if err != nil {
		return nil, 0, err
	}
	level, set := user["data_protection_level"]
	if user == nil || user["migration_status"] != nil || set && level != "standard" && level != "enhanced" {
		return nil, 0, synchttp.ErrPrivacyBlocked
	}
	auth, err := Authority(tx, uid)
	if err != nil {
		return nil, 0, err
	}
	current, ok := auth["generation"].(int64)
	if (!ok && auth["generation"] != nil) || Flag(auth, "blocked") || Flag(auth, "purging") {
		return nil, 0, synchttp.ErrPrivacyBlocked
	}
	return user, current, nil
}

// Flag uses Python truth testing for optional document fields.
func Flag(row map[string]any, key string) bool {
	return Truthy(row[key])
}

// Deleted follows merged recordings to their surviving target.
func Deleted(tx *docstore.Tx, uid, cid string, user map[string]any) (bool, error) {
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
		deleted, err := Doc(tx, "users", uid, "deleted_conversations", cid)
		if err != nil || deleted != nil {
			return deleted != nil, err
		}
		row, err := Doc(tx, "users", uid, "conversations", cid)
		if err != nil {
			return false, err
		}
		if len(seen) > 1 && row == nil {
			return false, synchttp.ErrPrivacyBlocked
		}
		if err := RecordingPolicy(user, row, len(seen) == 1); err != nil {
			return false, err
		}
		if !Flag(row, "deleted") {
			return false, nil
		}
		cid = pollValue[string](row["sync_merged_into"])
		if cid == "" {
			return true, nil
		}
	}
}

// RecordingPolicy distinguishes a direct disabled recording from a blocked ancestor.
func RecordingPolicy(user, row map[string]any, direct bool) error {
	if row["record_lane_owner"] != "batch_live_v1" {
		return nil
	}
	enabled, set := user["private_cloud_sync_enabled"]
	if row["private_cloud_sync_enabled"] != true || Truthy(row["uses_custom_stt"]) {
		return synchttp.ErrPrivacyBlocked
	}
	if !set || enabled == true {
		return nil
	}
	if direct && enabled == false && !Truthy(row["deleted"]) && !Truthy(row["discarded"]) && !Truthy(row["sync_merged_into"]) {
		return synchttp.ErrSyncDisabled
	}
	return synchttp.ErrPrivacyBlocked
}

// Doc returns nil for an absent document in the current transaction.
func Doc(tx *docstore.Tx, collection, key string, more ...string) (map[string]any, error) {
	ref, err := docstore.Doc(collection, key, more...)
	if err != nil {
		return nil, err
	}
	var doc map[string]any
	_, err = tx.Get(ref, &doc)
	return doc, err
}

// Authority reads the account’s batch privacy record by its hashed owner key.
func Authority(tx *docstore.Tx, uid string) (map[string]any, error) {
	return Doc(tx, "batch_pipeline_privacy", fmt.Sprintf("%x", sha256.Sum256([]byte(uid))))
}

// Truthy preserves Python truth testing for stored Firestore values.
func Truthy(v any) bool {
	switch value := v.(type) {
	case []any:
		return len(value) > 0
	case map[string]any:
		return len(value) > 0
	default:
		return v != nil && v != false && v != "" && v != int64(0) && v != float64(0)
	}
}

// ReadWAL decodes each length-prefixed Opus frame into a reusable PCM buffer.
func ReadWAL(ctx context.Context, data []byte, rate int, consume func([]byte) error) (count int, err error) {
	dec, err := opusdec.NewOpus(rate)
	if err != nil {
		return 0, err
	}
	defer func() {
		if e := dec.Close(); err == nil {
			err = e
		}
	}()
	var buf []byte
	for len(data) > 0 {
		if len(data) < 4 || ctx.Err() != nil {
			return 0, synchttp.ErrUnavailable
		}
		n := int(binary.LittleEndian.Uint32(data))
		data = data[4:]
		if n < 1 || n > 65536 || n > len(data) {
			return 0, synchttp.ErrUnavailable
		}
		buf, err = dec.Decode(buf[:0], data[:n])
		if err != nil {
			return 0, err
		}
		if err = consume(buf); err != nil {
			return 0, err
		}
		count++
		data = data[n:]
	}
	return count, nil
}

func pollValue[T any](v any) T {
	if value, ok := v.(T); ok {
		return value
	}
	var zero T
	return zero
}
