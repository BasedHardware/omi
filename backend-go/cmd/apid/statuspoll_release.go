package main

import (
	"context"
	"hash/crc32"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func waitingOnRelease(jobs []map[string]any) bool {
	held := false
	for _, job := range jobs {
		switch job["state"] {
		case "committed":
		case "result_ready":
			route := pollValue[map[string]any](job["stt_route"])
			if route["stt_route"] == "provider" && job["fresh_capture"] != true {
				held = true
			}
		default:
			return false
		}
	}
	return held
}

// The release heartbeat is an advisory interval, never permission to commit.
// Keep the one-minute observation outside the intake transaction.
func (b *batch) releaseHint(stage string) func(context.Context, apix.Call, string) int {
	var mu sync.Mutex
	var observed time.Time
	var state string
	return func(ctx context.Context, c apix.Call, id string) int {
		mu.Lock()
		defer mu.Unlock()
		if time.Since(observed) >= time.Minute {
			observed = time.Now()
			read, cancel := context.WithTimeout(ctx, 2*time.Second)
			defer cancel()
			var gate map[string]any
			err := b.docs.FencedRead(read, c, c.Tenant(), func(tx *docstore.Tx) error {
				var err error
				gate, err = heldwire.Doc(tx, "batch_pipeline_"+stage+"_backlog_release", "gate")
				return err
			})
			state = ""
			if err == nil && validRelease(gate, observed) {
				state = pollValue[string](gate["state"])
			}
		}
		checksum := crc32.ChecksumIEEE([]byte(id))
		switch state {
		case "open":
			return 3600000 + int(checksum%3600000)
		case "closed":
			return 14400000 + int(checksum%7200000)
		default:
			return 0
		}
	}
}

func validRelease(row map[string]any, now time.Time) bool {
	for _, field := range []string{"rate_per_hour", "reach_seconds", "window", "tokens_used"} {
		if v, ok := row[field].(int64); !ok || v < 0 {
			return false
		}
	}
	stamp, ok := row["updated_at"].(float64)
	if !ok {
		stamp = float64(pollValue[int64](row["updated_at"]))
	}
	age := float64(now.UnixMilli())/1000 - stamp
	if !(age >= 0 && age < 180) || pollValue[int64](row["window"]) > int64(stamp/3600) {
		return false
	}
	if len(row) == 6 {
		return true
	}
	if len(row) != 9 || row["schema_version"] != int64(2) || row["mode"] != "all" && row["mode"] != "allowlist_only" {
		return false
	}
	if reach := pollValue[int64](row["reach_seconds"]); reach > 0 && reach < 30*86400 {
		return false
	}
	keys, ok := row["owner_keys"].([]any)
	if !ok || len(keys) > 100 {
		return false
	}
	seen := map[string]bool{}
	for _, entry := range keys {
		key := pollValue[string](entry)
		if seen[key] || !pollDigest(key) {
			return false
		}
		seen[key] = true
	}
	return true
}
