package main

import (
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"os"
	"strconv"
	"sync"
	"time"
)

// One budget per serving process, measured in missing chunks per minute.
// A named QA owner can exercise the path while percentage enrollment is zero.
func missingRetryGate(now func() time.Time) func(string, int) bool {
	if os.Getenv("GO_BATCH_PHONE_RETRY_ENABLED") != "true" {
		return nil
	}
	if v := os.Getenv("GO_BATCH_GPU_SECOND_TRANSCRIBER"); v != "" && v != "on" {
		return nil
	}
	pct, parseErr := strconv.Atoi(os.Getenv("GO_BATCH_PHONE_RETRY_PERCENT"))
	qa := os.Getenv("GO_BATCH_PHONE_RETRY_OWNER_SHA256")
	limit, err := strconv.Atoi(os.Getenv("GO_BATCH_PHONE_RETRY_PER_MINUTE"))
	if parseErr != nil || err != nil || limit < 1 || limit > 128 || pct < 0 || pct > 100 {
		return nil
	}
	var mu sync.Mutex
	var until time.Time
	used := 0
	return func(uid string, n int) bool {
		hash := sha256.Sum256([]byte("phone-retry:" + uid))
		if n < 1 || int(binary.BigEndian.Uint32(hash[:4])%100) >= pct && fmt.Sprintf("%x", sha256.Sum256([]byte(uid))) != qa {
			return false
		}
		mu.Lock()
		defer mu.Unlock()
		if t := now(); !t.Before(until) {
			until = t.Add(time.Minute)
			used = 0
		}
		if n > limit-used {
			return false
		}
		used += n
		return true
	}
}
