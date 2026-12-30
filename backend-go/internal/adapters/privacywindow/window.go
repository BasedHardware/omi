// Package privacywindow invalidates the batch privacy decision cache after a commit that
// rotated an owner's batch_pipeline_privacy token, as Python's writers do at the commit
// boundary (backend/database/batch_privacy_write_cache.py invalidate_tokenless).
package privacywindow

import (
	"context"
	"errors"
	"strconv"
	"sync/atomic"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

const (
	// ttl is Python's TTL_SECONDS + 30: the marker outlives every decision made before it.
	ttl = "330"
	// The marker runs after the commit, before the response. Python bounds its client at
	// 50 ms and, after a Redis error, skips invalidation for REDIS_RETRY_SECONDS.
	callTimeout = 50 * time.Millisecond
	retryAfter  = 5 * time.Second
)

// script writes [revision, null, null] unless the cell already holds a revision at or
// after this commit. Python compares integers under WATCH; comparing the decimal digits
// keeps nanosecond precision that Lua numbers would lose. A cell Python could not parse
// is left alone, as its error path leaves it. Returns 1 when set, 0 when already newer,
// -1 when unreadable.
const script = `local raw = redis.call('GET', KEYS[1])
if raw then
  local changed = string.match(raw, '^%[(%d+),')
  if not changed then return -1 end
  local rev = ARGV[1]
  if #changed > #rev or (#changed == #rev and changed >= rev) then return 0 end
end
redis.call('SET', KEYS[1], ARGV[2], 'EX', ARGV[3])
return 1`

// Window writes the invalidation markers for one Firestore database.
type Window struct {
	redis    *redisx.Client
	clock    clock.Clock
	database string
	retryAt  atomic.Int64 // UnixNano before which a failed Redis is not called
}

// New returns the writer for project's database; empty means (default). The key embeds
// Python's client._database_string, projects/<project>/databases/<database>.
func New(redis *redisx.Client, c clock.Clock, project, database string) *Window {
	if database == "" {
		database = "(default)"
	}
	return &Window{redis: redis, clock: c, database: "projects/" + project + "/databases/" + database}
}

// Key is the Redis key Python's reader and writers share for one token document id.
func (w *Window) Key(token string) string {
	return "batch-privacy-write-window:v1:" + w.database + ":" + token
}

// Invalidate is a docstore.PrivacyCommits. Each token's rotation committed with the
// transaction; each marker is best-effort, as in Python, where a failure leaves the
// cached decision to its hard TTL.
func (w *Window) Invalidate(ctx context.Context, tokens []string, commit time.Time) {
	revision := strconv.FormatInt(commit.UnixNano(), 10)
	value := "[" + revision + ", null, null]"
	for _, token := range tokens {
		writeacct.Record(ctx, writeacct.PrivacyToken, writeacct.Committed)
		v, err := w.set(ctx, token, revision, value)
		switch {
		case err != nil || v.Int < 0:
			writeacct.Record(ctx, writeacct.PrivacyWindow, writeacct.Error)
		case v.Int == 0:
			writeacct.Record(ctx, writeacct.PrivacyWindow, writeacct.SkippedKnown)
		default:
			writeacct.Record(ctx, writeacct.PrivacyWindow, writeacct.Committed)
		}
	}
}

// set runs the script within callTimeout, even after the request has ended: the commit
// already happened. During the backoff after a failure it does not call Redis.
func (w *Window) set(ctx context.Context, token, revision, value string) (redisx.Value, error) {
	now := w.clock.Now().UnixNano()
	if now < w.retryAt.Load() {
		return redisx.Value{}, errBackoff
	}
	call, cancel := context.WithTimeout(context.WithoutCancel(ctx), callTimeout)
	defer cancel()
	v, err := w.redis.Do(call, "EVAL", script, "1", w.Key(token), revision, value, ttl)
	if err != nil {
		w.retryAt.Store(now + int64(retryAfter))
	}
	return v, err
}

var errBackoff = errors.New("privacywindow: Redis backoff after a failure")
