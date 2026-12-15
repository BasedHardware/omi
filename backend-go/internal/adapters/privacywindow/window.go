// Package privacywindow invalidates the batch privacy decision cache after a commit that
// rotated an owner's batch_pipeline_privacy token, as Python's writers do at the commit
// boundary (backend/database/batch_privacy_write_cache.py invalidate_tokenless).
package privacywindow

import (
	"context"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/writeacct"
)

// ttl is Python's TTL_SECONDS + 30: the marker outlives every decision made before it.
const ttl = "330"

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
	database string
}

// New returns the writer for project's database; empty means (default). The key embeds
// Python's client._database_string, projects/<project>/databases/<database>.
func New(redis *redisx.Client, project, database string) *Window {
	if database == "" {
		database = "(default)"
	}
	return &Window{redis: redis, database: "projects/" + project + "/databases/" + database}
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
		v, err := w.redis.Do(context.WithoutCancel(ctx), "EVAL", script, "1", w.Key(token), revision, value, ttl)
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
