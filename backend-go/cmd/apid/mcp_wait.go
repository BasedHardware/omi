package main

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"strconv"
	"sync"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Match database/voice_chat_wake.py: only consumers create or extend capture.
// The publisher uses XADD NOMKSTREAM MAXLEN 64 after persisting a message.
const openVoice = `
if redis.call('EXISTS',KEYS[1]) == 0 then
  redis.call('XADD',KEYS[1],'0-1','init','1')
end
redis.call('EXPIRE',KEYS[1],120)
return 1`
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
	redis := v.batch.voiceRedis
	if _, err := redis.Do(ctx, "EVAL", openVoice, "1", key); err != nil {
		return "", nil, err
	}
	ms := time.Until(deadline).Milliseconds()
	// Redis BLOCK 0 never returns.
	if ms <= 0 {
		return "", nil, context.DeadlineExceeded
	}
	reply, err := redis.Do(ctx, "XREAD", "COUNT", "64", "BLOCK", strconv.FormatInt(ms, 10), "STREAMS", key, after)
	if err != nil {
		return "", nil, err
	}
	return voiceRows(reply, key, after)
}

func voiceRows(reply redisx.Value, key, after string) (string, []string, error) {
	invalid := errors.New("malformed voice stream")
	if reply.Nil {
		return after, nil, nil
	}
	if len(reply.Items) != 1 || len(reply.Items[0].Items) != 2 || reply.Items[0].Items[0].Str != key {
		return "", nil, invalid
	}
	rows := reply.Items[0].Items[1].Items
	if len(rows) == 0 || len(rows) > 64 {
		return "", nil, invalid
	}
	ids := make([]string, 0, len(rows))
	for _, row := range rows {
		if len(row.Items) != 2 || row.Items[0].Str == "" {
			return "", nil, invalid
		}
		after = row.Items[0].Str
		fields := row.Items[1].Items
		if len(fields) == 0 || len(fields)%2 != 0 {
			return "", nil, invalid
		}
		for i := 0; i < len(fields); i += 2 {
			if fields[i].Str == "id" {
				ids = append(ids, fields[i+1].Str)
			}
		}
	}
	return after, ids, nil
}
