package main

import (
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"os"
	"sync"
	"time"
)

// One process budget, charged only at admission. A second read before
// commit must see the owner still enabled, without using budget twice.
func missingRetryGate(now func() time.Time) func(map[string]any, string, int) bool {
	if v := os.Getenv("GO_BATCH_GPU_SECOND_TRANSCRIBER"); v != "" && v != "on" {
		return nil
	}
	var mu sync.Mutex
	var until time.Time
	var used int64
	return func(policy map[string]any, uid string, n int) bool {
		pct, ok := policy["percent"].(int64)
		limit, validLimit := policy["chunks_per_minute"].(int64)
		if policy["schema_version"] != int64(1) || policy["environment"] != "prod" || policy["open"] != true || !ok || !validLimit || pct < 0 || pct > 100 || limit < 1 || limit > 128 || n < 0 {
			return false
		}
		hash := sha256.Sum256([]byte("phone-retry:" + uid))
		if int64(binary.BigEndian.Uint32(hash[:4])%100) >= pct && fmt.Sprintf("%x", sha256.Sum256([]byte(uid))) != policy["qa_owner_sha256"] {
			return false
		}
		if n == 0 {
			return true
		}
		mu.Lock()
		defer mu.Unlock()
		if t := now(); !t.Before(until) {
			until = t.Add(time.Minute)
			used = 0
		}
		if int64(n) > limit-used {
			return false
		}
		used += int64(n)
		return true
	}
}
