package deletionmarkercache

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"os"
	"os/exec"
	"regexp"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/deletionmarkercache/deletionmarkercachetest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const pythonCache = "../../../../backend/database/fsr_read_cache.py"

// marker is a Firestore stand-in that counts billed reads.
type marker struct {
	reads  atomic.Int64
	fields atomic.Pointer[map[string]any]
	err    error
	during func() // runs inside the read, after the snapshot: a concurrent writer
}

func (m *marker) ReadDeletionMarker(context.Context, string) (map[string]any, error) {
	m.reads.Add(1)
	if m.during != nil {
		defer m.during()
	}
	if m.err != nil {
		return nil, m.err
	}
	var fields map[string]any // nil: no marker
	if f := m.fields.Load(); f != nil {
		fields = *f
	}
	return fields, nil
}

func (m *marker) set(fields map[string]any) { m.fields.Store(&fields) }

// steppingClock advances step on every Now, to model a slow Firestore read.
type steppingClock struct {
	now  time.Time
	step time.Duration
}

func (c *steppingClock) Now() time.Time {
	c.now = c.now.Add(c.step)
	return c.now
}
func (c *steppingClock) After(time.Duration) <-chan time.Time { return nil }

func newCache(t *testing.T, r *marker, client *redisx.Client, step time.Duration) *Cache {
	t.Helper()
	return newCacheTTL(t, r, client, step, MaxTTL)
}

func newCacheTTL(t *testing.T, r *marker, client *redisx.Client, step, ttl time.Duration) *Cache {
	t.Helper()
	c, err := New(r, client, "based-hardware", "omi-uc1", ttl, &steppingClock{now: time.Unix(0, 0), step: step}, prometheus.NewRegistry())
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func uid(t *testing.T) string {
	t.Helper()
	var b [8]byte
	if _, err := rand.Read(b[:]); err != nil {
		t.Fatal(err)
	}
	return "uid" + hex.EncodeToString(b[:])
}

// count reads one result's counter without pulling in prometheus/testutil.
func count(c *Cache, result string) float64 {
	var m dto.Metric
	if err := c.results.WithLabelValues(result).Write(&m); err != nil {
		return -1
	}
	return m.GetCounter().GetValue()
}

func keysFor(u string) (generation, writers, data string) {
	root, _ := rootKey(u)
	return root + ":generation", root + ":writers", root + `:data:absent:["based-hardware","omi-uc1"]`
}

// pythonScript returns one of fsr_read_cache.py's Lua scripts, read from Python's source.
func pythonScript(t *testing.T, name string) string {
	t.Helper()
	src, err := os.ReadFile(pythonCache)
	if err != nil {
		t.Fatal(err)
	}
	m := regexp.MustCompile(`(?ms)^` + name + ` = """(.*?)"""`).FindSubmatch(src)
	if m == nil {
		t.Fatalf("%s not found in %s", name, pythonCache)
	}
	return string(m[1])
}

// pythonWriter runs Python's _BEGIN or _END for u, as fsr_read_cache.writing does.
func pythonWriter(t *testing.T, client *redisx.Client, name, u, token string) {
	t.Helper()
	gen, writers, _ := keysFor(u)
	args := []string{"EVAL", pythonScript(t, name), "2", gen, writers, token}
	if name == "_END" {
		args = append(args, newGeneration())
	}
	if _, err := client.Do(t.Context(), append(args, "60")...); err != nil {
		t.Fatal(err)
	}
}

func TestScriptsArePythons(t *testing.T) {
	if pythonScript(t, "_READ") != readScript || pythonScript(t, "_PUBLISH") != publishScript ||
		pythonScript(t, "_BEGIN") != deletionmarkercachetest.Begin || pythonScript(t, "_END") != deletionmarkercachetest.End {
		t.Fatal("Go's scripts differ from backend/database/fsr_read_cache.py")
	}
	src, err := os.ReadFile(pythonCache)
	if err != nil {
		t.Fatal(err)
	}
	for _, want := range []string{
		`'deletion_marker_cache': ('FSR_DELETION_NEGATIVE_TTL_SECONDS', 30),`,
		`return 'fsr:s4:v2:' + json.dumps([family, uid], separators=(',', ':'))`,
		`keys = (root + ':generation', root + ':writers', root + ':data:' + variant)`,
		`return 2 * ttl(env_name, default)`,
	} {
		if !strings.Contains(string(src), want) {
			t.Fatalf("Python's cache changed shape; recheck this port: missing %q", want)
		}
	}
}

func TestRootKeyMatchesPythonOrSkipsTheCache(t *testing.T) {
	if got, ok := rootKey("abc-DEF_09"); !ok || got != `fsr:s4:v2:["deletion_marker_cache","abc-DEF_09"]` {
		t.Fatalf("root %q %v", got, ok)
	}
	for _, u := range []string{"", `a"b`, `a\b`, "é", "a\nb"} {
		if _, ok := rootKey(u); ok {
			t.Fatalf("%q must not be cached: Python escapes it", u)
		}
	}
}

func TestRequestsInsideTheTTLBillOneRead(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	c := newCache(t, r, client, time.Millisecond)
	u := uid(t)
	const n = 50
	for range n {
		if fields, err := c.ReadDeletionMarker(t.Context(), u); err != nil || fields != nil {
			t.Fatalf("absent marker read as %v, %v", fields, err)
		}
	}
	if r.reads.Load() != 1 || count(c, "miss") != 1 || count(c, "hit") != n-1 {
		t.Fatalf("%d requests billed %d reads (hit %v, miss %v); want 1", n, r.reads.Load(), count(c, "hit"), count(c, "miss"))
	}
	_, _, data := keysFor(u)
	pttl, err := client.Do(t.Context(), "PTTL", data)
	if err != nil || pttl.Int <= 0 || pttl.Int > MaxTTL.Milliseconds() {
		t.Fatalf("entry expiry %d ms, %v; want within Python's 30 s", pttl.Int, err)
	}
}

func TestTTLSecondsMatchesPython(t *testing.T) {
	for _, tc := range []struct {
		raw  string
		set  bool
		want time.Duration
	}{
		{"", false, 30 * time.Second}, {"5", true, 5 * time.Second}, {" 7 ", true, 7 * time.Second},
		{"0", true, time.Second}, {"-3", true, time.Second}, {"45", true, 30 * time.Second}, {"abc", true, 30 * time.Second},
	} {
		if got := TTLSeconds(tc.raw, tc.set); got != tc.want {
			t.Fatalf("TTLSeconds(%q, %v) = %v; Python's ttl() gives %v", tc.raw, tc.set, got, tc.want)
		}
	}
}

// A lowered FSR_DELETION_NEGATIVE_TTL_SECONDS bounds Go's entry, its generation and the
// accepted read age exactly as it bounds Python's.
func TestLoweredTTLLimitsTheEntry(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	ttl := 5 * time.Second
	c := newCacheTTL(t, r, client, time.Millisecond, ttl)
	u := uid(t)
	if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil {
		t.Fatal(err)
	}
	gen, _, data := keysFor(u)
	if v, err := client.Do(t.Context(), "PTTL", data); err != nil || v.Int <= 0 || v.Int > ttl.Milliseconds() {
		t.Fatalf("entry expiry %d ms, %v; want within %v", v.Int, err, ttl)
	}
	if v, err := client.Do(t.Context(), "TTL", gen); err != nil || v.Int <= 0 || v.Int > 2*int64(ttl/time.Second) {
		t.Fatalf("generation expiry %d s, %v; want within %v", v.Int, err, 2*ttl)
	}
	slow, su := newCacheTTL(t, &marker{}, client, ttl, ttl), uid(t) // the read took the whole lowered window
	if _, err := slow.ReadDeletionMarker(t.Context(), su); err != nil {
		t.Fatal(err)
	}
	_, _, slowData := keysFor(su)
	if v, err := client.Do(t.Context(), "EXISTS", slowData); err != nil || v.Int != 0 {
		t.Fatalf("a read slower than the lowered TTL was published (exists %d, %v)", v.Int, err)
	}
	if _, err := New(r, client, "p", "", 31*time.Second, c.clock, prometheus.NewRegistry()); err == nil {
		t.Fatal("a TTL above Python's 30 s cap was accepted")
	}
}

func TestPythonWriterFenceIsSeenAtOnce(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	c := newCache(t, r, client, time.Millisecond)
	u := uid(t)
	if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil {
		t.Fatal(err)
	}
	// Python's writing(): _BEGIN, the marker write, then _END.
	token := newGeneration()
	pythonWriter(t, client, "_BEGIN", u, token)
	r.set(map[string]any{"wipe_status": "pending_deletion"})
	fields, err := c.ReadDeletionMarker(t.Context(), u)
	if err != nil || fields["wipe_status"] != "pending_deletion" || count(c, "fenced") != 1 {
		t.Fatalf("read during the write returned %v, %v (fenced %v); want the new marker", fields, err, count(c, "fenced"))
	}
	pythonWriter(t, client, "_END", u, token)
	for range 3 {
		fields, err = c.ReadDeletionMarker(t.Context(), u)
		if err != nil || fields["wipe_status"] != "pending_deletion" {
			t.Fatalf("read after the write returned %v, %v; want the marker", fields, err)
		}
	}
	if r.reads.Load() != 5 || count(c, "hit") != 0 {
		t.Fatalf("a found marker must be read every time: %d reads, %v hits", r.reads.Load(), count(c, "hit"))
	}
}

// A Python writer that runs while Go's Firestore read is in flight changes the generation, so
// Go's publish of the absent answer it read before the write is refused (Python's CAS).
func TestWriterDuringTheReadCancelsThePublish(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	c := newCache(t, r, client, time.Millisecond)
	u := uid(t)
	r.during = func() {
		token := newGeneration()
		pythonWriter(t, client, "_BEGIN", u, token)
		r.set(map[string]any{"wipe_status": "pending_deletion"})
		pythonWriter(t, client, "_END", u, token)
	}
	if fields, err := c.ReadDeletionMarker(t.Context(), u); err != nil || fields != nil {
		t.Fatalf("the read before the write saw %v, %v", fields, err)
	}
	r.during = nil
	_, _, data := keysFor(u)
	if v, err := client.Do(t.Context(), "EXISTS", data); err != nil || v.Int != 0 {
		t.Fatalf("a publish across a generation change was kept (exists %d, %v)", v.Int, err)
	}
	if fields, err := c.ReadDeletionMarker(t.Context(), u); err != nil || fields["wipe_status"] != "pending_deletion" || r.reads.Load() != 2 {
		t.Fatalf("next read %v, %v after %d reads; want the marker from Firestore", fields, err, r.reads.Load())
	}
}

func TestAMarkerIsNeverCached(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	r.set(map[string]any{"wipe_status": "cancelled"})
	c := newCache(t, r, client, time.Millisecond)
	u := uid(t)
	for range 3 {
		if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil {
			t.Fatal(err)
		}
	}
	_, _, data := keysFor(u)
	if v, err := client.Do(t.Context(), "EXISTS", data); err != nil || v.Int != 0 || r.reads.Load() != 3 {
		t.Fatalf("found marker published (exists %d, %v) or not reread (%d reads)", v.Int, err, r.reads.Load())
	}
	// An entry carrying a found status (Python with DELETION_MARKER_FOUND_CACHE on) is refused.
	gen, _, _ := keysFor(u)
	g, err := client.Do(t.Context(), "GET", gen)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = client.Do(t.Context(), "SET", data, `{"generation": "`+g.Str+`", "payload": "cancelled"}`, "EX", "30"); err != nil {
		t.Fatal(err)
	}
	if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil || r.reads.Load() != 4 || count(c, "hit") != 0 {
		t.Fatalf("found entry served from cache: %d reads, %v hits, %v", r.reads.Load(), count(c, "hit"), err)
	}
}

func TestStaleGenerationIsAMiss(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	c := newCache(t, r, client, time.Millisecond)
	u := uid(t)
	gen, _, data := keysFor(u)
	if _, err := client.Do(t.Context(), "SET", gen, "new", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	if _, err := client.Do(t.Context(), "SET", data, `{"generation": "old", "payload": null}`, "EX", "30"); err != nil {
		t.Fatal(err)
	}
	if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil || r.reads.Load() != 1 || count(c, "miss") != 1 {
		t.Fatalf("stale entry: %d reads, miss %v, %v", r.reads.Load(), count(c, "miss"), err)
	}
	// The miss republished under the current generation (TIME read separately).
	if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil || r.reads.Load() != 1 || count(c, "hit") != 1 {
		t.Fatalf("republished entry not reused: %d reads, %v", r.reads.Load(), err)
	}
}

func TestSlowReadIsNotPublished(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	c := newCache(t, r, client, MaxTTL) // every Now moves 30 s: the read took the whole window.
	u := uid(t)
	for range 2 {
		if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil {
			t.Fatal(err)
		}
	}
	if r.reads.Load() != 2 {
		t.Fatalf("a read that outlived the TTL was published: %d reads", r.reads.Load())
	}
}

func TestRedisFailureStillReadsFirestore(t *testing.T) {
	down, err := redisx.New(redisx.Config{Addr: "127.0.0.1:1", DialTimeout: 50 * time.Millisecond})
	if err != nil {
		t.Fatal(err)
	}
	r := &marker{}
	c := newCache(t, r, down, time.Millisecond)
	u := uid(t)
	for range 3 {
		if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil {
			t.Fatal(err)
		}
	}
	if r.reads.Load() != 3 || count(c, "error") != 3 {
		t.Fatalf("Redis down: %d reads, %v errors; want a Firestore read each time", r.reads.Load(), count(c, "error"))
	}
	r.set(map[string]any{"wipe_status": "running"})
	if fields, err := c.ReadDeletionMarker(t.Context(), u); err != nil || fields["wipe_status"] != "running" {
		t.Fatalf("Redis down hid the marker: %v, %v", fields, err)
	}
	failing := &marker{err: errors.New("firestore unavailable")}
	if _, err := newCache(t, failing, down, time.Millisecond).ReadDeletionMarker(t.Context(), u); err == nil {
		t.Fatal("an unreadable marker must stay an error")
	}
}

func TestOffReadsFirestoreWithoutRedis(t *testing.T) {
	r := &marker{}
	c := newCache(t, r, nil, time.Millisecond)
	for range 3 {
		if _, err := c.ReadDeletionMarker(t.Context(), "u1"); err != nil {
			t.Fatal(err)
		}
	}
	if r.reads.Load() != 3 || count(c, "off") != 3 {
		t.Fatalf("off: %d reads", r.reads.Load())
	}
}

// TestPythonSharesTheEntry runs Python's own fsr_read_cache against the same Redis: Python's
// cached_read reuses Go's entry without a fetch, and Python's writing() makes Go read again.
// Set OMI_TEST_DELETION_CACHE_PYTHON to backend's Python (e.g. backend/.venv/bin/python).
func TestPythonSharesTheEntry(t *testing.T) {
	python := os.Getenv("OMI_TEST_DELETION_CACHE_PYTHON")
	if python == "" {
		t.Skip("OMI_TEST_DELETION_CACHE_PYTHON not set")
	}
	client := redistest.Open(t, os.Getenv)
	r := &marker{}
	c := newCache(t, r, client, time.Millisecond)
	u := uid(t)
	if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil {
		t.Fatal(err)
	}
	host, port, _ := strings.Cut(os.Getenv(redistest.AddrEnv), ":")
	const script = `
import sys
from database import fsr_read_cache as f
class Plane:
    project, _database = 'based-hardware', 'omi-uc1'
uid, python_uid = sys.argv[1], sys.argv[2]
variant = 'absent:' + f.plane_id(Plane())
def fetch():
    raise SystemExit('python fetched: the Go entry was not reused')
assert f.cached_read('deletion_marker_cache', uid, variant, fetch, seconds=30, cacheable=lambda s: s is None) is None
with f.writing('deletion_marker_cache', uid):
    pass
# Python publishes an absent marker for python_uid; Go must reuse it.
assert f.cached_read('deletion_marker_cache', python_uid, variant, lambda: None, seconds=30,
                     cacheable=lambda s: s is None) is None
print('ok')
`
	pythonUID := uid(t)
	cmd := exec.CommandContext(t.Context(), python, "-c", script, u, pythonUID)
	cmd.Dir = "../../../../backend"
	cmd.Env = append(cmd.Environ(), "PYTHONPATH=.", "REDIS_DB_HOST="+host, "REDIS_DB_PORT="+port,
		"REDIS_DB_PASSWORD="+os.Getenv(redistest.PasswordEnv), `FIRESTORE_READ_LEVERS={"deletion_marker_cache":100}`)
	out, err := cmd.CombinedOutput()
	if err != nil || !strings.HasSuffix(strings.TrimSpace(string(out)), "ok") {
		t.Fatalf("Python: %v\n%s", err, out)
	}
	if _, err := c.ReadDeletionMarker(t.Context(), u); err != nil || r.reads.Load() != 2 {
		t.Fatalf("after Python's writer Go read %d times; want a fresh read (2), %v", r.reads.Load(), err)
	}
	if _, err := c.ReadDeletionMarker(t.Context(), pythonUID); err != nil || r.reads.Load() != 2 || count(c, "hit") != 1 {
		t.Fatalf("Go did not reuse Python's entry: %d reads, %v hits, %v", r.reads.Load(), count(c, "hit"), err)
	}
}
