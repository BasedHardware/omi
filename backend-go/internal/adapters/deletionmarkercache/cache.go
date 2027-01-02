// Package deletionmarkercache gives a shell's account-deletion gate the cache Python's request
// fence uses: family deletion_marker_cache in backend/database/fsr_read_cache.py. It shares
// Python's Redis keys, Lua scripts and envelope, so Python's marker writers (cache_writer)
// fence Go's readers too, and both runtimes reuse one entry.
//
// Only an absent marker is cached, for at most 30 s from a Redis TIME read before the
// Firestore read, exactly as Python does with DELETION_MARKER_FOUND_CACHE off. Every Redis
// failure reads Firestore; a Firestore failure is returned, never read as "no marker".
package deletionmarkercache

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strconv"
	"strings"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

const (
	family = "deletion_marker_cache"
	// MaxTTL is Python's cap for the family (_CACHE_TTLS): the longest an entry may live.
	MaxTTL = 30 * time.Second
	// redisTimeout matches the 0.1 s socket timeout of Python's cache client.
	redisTimeout = 100 * time.Millisecond
)

// readScript and publishScript are _READ and _PUBLISH from backend/database/fsr_read_cache.py,
// byte for byte (TestScriptsArePythons).
const readScript = `
if redis.call('SCARD', KEYS[2]) > 0 then return {} end
local generation = redis.call('GET', KEYS[1])
if generation then
    local raw = redis.call('GET', KEYS[3])
    if raw then return {generation, raw, ''} end
else
    generation = ARGV[1]
    redis.call('SET', KEYS[1], generation, 'NX', 'EX', ARGV[2])
end
local now = redis.call('TIME')
return {generation, '', now[1] * 1000 + math.floor(now[2] / 1000)}
`

const publishScript = `
if redis.call('SCARD', KEYS[2]) == 0 and redis.call('GET', KEYS[1]) == ARGV[1] then
    local now = redis.call('TIME')
    local remaining = tonumber(ARGV[3]) - (now[1] * 1000 + math.floor(now[2] / 1000))
    if remaining > 0 then
        return redis.call('SET', KEYS[3], ARGV[2], 'PX', remaining)
    end
end
return 0
`

// Reader reads account_deletions/{uid}. Absent is a nil map; an unreadable marker is an error.
type Reader interface {
	ReadDeletionMarker(ctx context.Context, uid string) (map[string]any, error)
}

// Cache reads the marker through Python's deletion_marker_cache entry.
type Cache struct {
	reader  Reader
	redis   *redisx.Client
	variant string
	ttl     time.Duration
	clock   clock.Clock
	results *prometheus.CounterVec
	// lostPublishes counts absent answers read but not stored (Python's publish _failure).
	lostPublishes prometheus.Counter
}

// New returns a cache over reader. A nil redis turns the cache off: every call reads
// Firestore. project and database name the Firestore plane, as Python's plane_id does; an
// empty database is the default one. ttl is Python's FSR_DELETION_NEGATIVE_TTL_SECONDS
// (TTLSeconds parses it), 1 s to MaxTTL.
func New(reader Reader, redis *redisx.Client, project, database string, ttl time.Duration, c clock.Clock, reg prometheus.Registerer) (*Cache, error) {
	if reader == nil || c == nil || reg == nil {
		return nil, errors.New("deletionmarkercache: reader, clock and registerer are required")
	}
	if ttl < time.Second || ttl > MaxTTL {
		return nil, errors.New("deletionmarkercache: ttl must be 1 to 30 seconds")
	}
	if database == "" {
		database = "(default)"
	}
	plane, err := json.Marshal([]string{project, database})
	if err != nil {
		return nil, err
	}
	results := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: "omi_apid_deletion_gate_total",
		Help: "Account-deletion gate lookups by result: hit (no Firestore read), miss, confirmed (a marker that permits access, reused within one request with no Firestore read), fenced (a marker writer is active), error (Redis) or off.",
	}, []string{"result"})
	lost := prometheus.NewCounter(prometheus.CounterOpts{
		Name: "omi_apid_deletion_gate_publish_errors_total",
		Help: "Absent deletion markers read from Firestore that Redis failed to store; each costs a later read.",
	})
	for _, collector := range []prometheus.Collector{results, lost} {
		if err := reg.Register(collector); err != nil {
			return nil, err
		}
	}
	return &Cache{reader: reader, redis: redis, variant: "absent:" + string(plane), ttl: ttl, clock: c, results: results, lostPublishes: lost}, nil
}

// ReadDeletionMarker returns the marker's fields, nil when absent, as Reader does.
func (c *Cache) ReadDeletionMarker(ctx context.Context, uid string) (map[string]any, error) {
	fields, _, err := c.read(ctx, uid)
	return fields, err
}

// read also returns the writer generation the answer was read under, "" when Redis did not
// name one. Request reuses a marker that permits access only under that generation.
func (c *Cache) read(ctx context.Context, uid string) (map[string]any, string, error) {
	root, ok := rootKey(uid)
	if c.redis == nil || !ok {
		c.results.WithLabelValues("off").Inc()
		return c.unfenced(ctx, uid)
	}
	keys := []string{root + ":generation", root + ":writers", root + ":data:" + c.variant}
	// Python's _generation_ttl: twice the entry TTL, in seconds.
	generationTTL := strconv.FormatInt(int64(2*c.ttl/time.Second), 10)
	state, err := c.eval(ctx, readScript, keys, newGeneration(), generationTTL)
	if err == nil && len(state.Items) != 0 && len(state.Items) != 3 {
		err = errors.New("deletionmarkercache: unexpected read reply")
	}
	if err != nil {
		c.results.WithLabelValues("error").Inc()
		return c.unfenced(ctx, uid)
	}
	if len(state.Items) == 0 {
		// A writer is between Python's _BEGIN and _END: read Firestore, publish nothing.
		c.results.WithLabelValues("fenced").Inc()
		return c.unfenced(ctx, uid)
	}
	generation, raw, observed := state.Items[0].Str, state.Items[1].Str, state.Items[2].Int
	if raw != "" {
		var envelope struct {
			Generation string          `json:"generation"`
			Payload    json.RawMessage `json:"payload"`
		}
		if json.Unmarshal([]byte(raw), &envelope) != nil {
			c.results.WithLabelValues("error").Inc()
			return c.unfenced(ctx, uid)
		}
		// Only "absent" is ever accepted; a found status is read from Firestore.
		if envelope.Generation == generation && string(envelope.Payload) == "null" {
			c.results.WithLabelValues("hit").Inc()
			var absent map[string]any // the Reader contract's missing marker: nil fields, no error
			return absent, generation, nil
		}
	}
	c.results.WithLabelValues("miss").Inc()
	if observed <= 0 {
		// _READ skips TIME when it returned an entry; that entry was rejected above.
		observed = c.redisNowMS(ctx)
	}
	started := c.clock.Now()
	fields, err := c.reader.ReadDeletionMarker(ctx, uid)
	if err != nil || fields != nil {
		return fields, generation, err
	}
	// A slow Firestore read must not extend the accepted age.
	if observed > 0 && c.clock.Now().Sub(started) < c.ttl {
		c.publish(ctx, keys, generation, observed)
	}
	return fields, generation, nil
}

// unfenced reads Firestore with no generation to confirm the answer by.
func (c *Cache) unfenced(ctx context.Context, uid string) (map[string]any, string, error) {
	fields, err := c.reader.ReadDeletionMarker(ctx, uid)
	return fields, "", err
}

// publish stores an absent answer under generation until observed + 30 s (Redis time). A lost
// publish costs a later read, nothing else; Python counts and drops it the same way.
func (c *Cache) publish(ctx context.Context, keys []string, generation string, observed int64) {
	envelope := `{"generation": ` + strconv.Quote(generation) + `, "payload": null}`
	deadline := strconv.FormatInt(observed+c.ttl.Milliseconds(), 10)
	if _, err := c.eval(ctx, publishScript, keys, generation, envelope, deadline); err != nil {
		c.lostPublishes.Inc()
	}
}

// eval runs script under the cache's Redis deadline. Python sends the same script by SHA;
// EVAL runs the identical source, so both name one script.
func (c *Cache) eval(ctx context.Context, script string, keys []string, args ...string) (redisx.Value, error) {
	ctx, cancel := context.WithTimeout(ctx, redisTimeout)
	defer cancel()
	call := append([]string{"EVAL", script, strconv.Itoa(len(keys))}, keys...)
	return c.redis.Do(ctx, append(call, args...)...)
}

// redisNowMS is Redis TIME in milliseconds, or 0 when it cannot be read (then nothing is published).
func (c *Cache) redisNowMS(ctx context.Context) int64 {
	ctx, cancel := context.WithTimeout(ctx, redisTimeout)
	defer cancel()
	v, err := c.redis.Do(ctx, "TIME")
	if err != nil || len(v.Items) != 2 {
		return 0
	}
	seconds, err1 := strconv.ParseInt(v.Items[0].Str, 10, 64)
	micros, err2 := strconv.ParseInt(v.Items[1].Str, 10, 64)
	if err1 != nil || err2 != nil {
		return 0
	}
	return seconds*1000 + micros/1000
}

// rootKey is Python's _root: 'fsr:s4:v2:' + json.dumps([family, uid], separators=(',', ':')).
// Python escapes every byte outside printable ASCII and '"' and '\'; such a uid is not cached
// rather than risk a key Python's writers would not fence.
func rootKey(uid string) (string, bool) {
	if uid == "" {
		return "", false
	}
	for i := 0; i < len(uid); i++ {
		if b := uid[i]; b < 0x20 || b > 0x7e || b == '"' || b == '\\' {
			return "", false
		}
	}
	return `fsr:s4:v2:["` + family + `","` + uid + `"]`, true
}

// newGeneration is a fresh 128-bit hex token, as Python's uuid4().hex.
func newGeneration() string {
	var b [16]byte
	_, _ = rand.Read(b[:]) // crypto/rand.Read never fails on supported platforms.
	return hex.EncodeToString(b[:])
}

// TTLSeconds is Python's ttl('FSR_DELETION_NEGATIVE_TTL_SECONDS', 30): unset or not an
// integer is 30, below 1 is 1, above the 30 s cap is 30.
func TTLSeconds(raw string, set bool) time.Duration {
	seconds := int64(MaxTTL / time.Second)
	if set {
		if v, err := strconv.ParseInt(strings.TrimSpace(raw), 10, 64); err == nil {
			seconds = max(1, v)
		}
	}
	return time.Duration(min(seconds, int64(MaxTTL/time.Second))) * time.Second
}
