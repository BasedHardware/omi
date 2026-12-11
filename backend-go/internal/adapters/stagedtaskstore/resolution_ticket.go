package stagedtaskstore

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// These are the staged-promote writer scripts from backend/database/staged_promote_cache.py.
const (
	promoteBegin = `
redis.call('SET', KEYS[1], '!busy')
if redis.call('HGET', KEYS[2], 'poison') then return 0 end
redis.call('HSET', KEYS[2], ARGV[1], '1')
return 1
`
	promoteEnd = `
redis.call('SET', KEYS[1], '!busy')
local tracked = redis.call('HGET', KEYS[2], ARGV[1])
if not tracked or ARGV[2] ~= '1' then
    redis.call('HSET', KEYS[2], 'poison', '1')
end
redis.call('HDEL', KEYS[2], ARGV[1])
if redis.call('HLEN', KEYS[2]) == 0 then
    redis.call('SET', KEYS[1], ARGV[3], 'EX', ARGV[4])
    return 1
end
return 0
`
	candidateVersionTTL = "604800" // Seven days, shared with Python.
)

func promoteVersionKey(uid string) string {
	digest := sha256.Sum256([]byte(uid))
	return "staged-promote-empty:v1:version:{" + hex.EncodeToString(digest[:]) + "}"
}

func compatibilityVersionKey(uid string) string { return "fsr:s5:candidates:version:" + uid }

func versionToken() string {
	var bytes [16]byte
	_, _ = rand.Read(bytes[:])
	return hex.EncodeToString(bytes[:])
}

func (s *ResolutionStore) beginCandidateWrite(ctx context.Context, uid string) func() {
	key := promoteVersionKey(uid)
	ticket := versionToken()
	bounded, cancel := context.WithTimeout(ctx, 100*time.Millisecond)
	reply, err := s.redis.Do(bounded, "EVAL", promoteBegin, "2", key, key+":writers", ticket)
	cancel()
	began := err == nil && reply.Int == 1
	return func() {
		cleanup, cancel := pg.Cleanup(ctx, 2*time.Second)
		defer cancel()
		rotation, stop := context.WithTimeout(cleanup, 100*time.Millisecond)
		rotated, err := s.redis.Do(rotation, "SET", compatibilityVersionKey(uid), versionToken(), "EX", candidateVersionTTL)
		stop()
		confirmed := "0"
		if began && err == nil && rotated.Str == "OK" {
			confirmed = "1"
		}
		if _, err := s.redis.Do(cleanup, "EVAL", promoteEnd, "2",
			key, key+":writers", ticket, confirmed, versionToken(), candidateVersionTTL); err != nil {
			// If release did not run, the busy version keeps readers off the cache.
			return
		}
	}
}
