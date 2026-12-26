package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/inboxwire"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const voiceCapacity = 4
const voiceRedisGrace = 2 * time.Second

// Only the default wait crosses the 30s apid load balancer. Charge slow
// admission and rate limiting against the wait, preserving the full recheck
// budget and two seconds for response delivery. Explicit waits stay on Python.
func voiceDeadline(start, now time.Time, d time.Duration) time.Time {
	deadline := now.Add(d)
	if d == 20*time.Second {
		limit := start.Add(30*time.Second - voiceRedisGrace - mcpBudget - 2*time.Second)
		if deadline.After(limit) {
			return limit
		}
	}
	return deadline
}

type voiceWait struct {
	batch  *batch
	auth   mcpAuth
	mu     sync.Mutex
	active map[string]bool
}

func voiceKey(uid string) string {
	return fmt.Sprintf("chat:voice-wake:%x", sha256.Sum256([]byte(uid)))
}

func (v *voiceWait) Wait(ctx context.Context, c apix.Call, after string, d time.Duration) (string, []string, error) {
	uid := c.Tenant()
	v.mu.Lock()
	if v.active[uid] || len(v.active) >= voiceCapacity {
		v.mu.Unlock()
		return "", nil, errors.New("voice wait busy")
	}
	v.active[uid] = true
	v.mu.Unlock()
	defer func() { v.mu.Lock(); delete(v.active, uid); v.mu.Unlock() }()

	state, ok := ctx.Value(mcpScopeKey{}).(*mcpAdmission)
	if !ok {
		return "", nil, errors.New("missing voice admission")
	}
	deadline := voiceDeadline(state.started, time.Now(), d)
	ctx, cancel := context.WithDeadline(ctx, deadline.Add(voiceRedisGrace))
	defer cancel()
	go func() {
		select {
		case <-v.batch.drain:
			cancel()
		case <-ctx.Done():
		}
	}()
	key := voiceKey(uid)
	return inboxwire.ReadStream(ctx, v.batch.voiceRedis, key, after, deadline)
}
