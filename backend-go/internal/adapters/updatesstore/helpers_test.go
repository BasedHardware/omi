package updatesstore_test

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

var now = time.Date(2026, 12, 10, 21, 0, 0, 0, time.UTC)

type live struct{ err error }

func (l live) Err() error { return l.err }

// lister is GitHub as the store sees it: it answers with what the test set and counts asks.
type lister struct {
	mu      sync.Mutex
	refresh rules.Refresh
	asked   int
	kept    []bool
	byTag   map[string]json.RawMessage
}

func (l *lister) ByTag(_ context.Context, tag string) (json.RawMessage, bool) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.asked++
	release, ok := l.byTag[tag]
	return release, ok
}

func (l *lister) List(_ context.Context, _ interface{ Err() error }, keep func(string) bool) rules.Refresh {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.asked++
	l.kept = []bool{keep("Omi_CV1_v3.0.21"), keep("v0.11.300+11300-macos")}
	return l.refresh
}

func (l *lister) asks() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.asked
}

type events struct {
	mu   sync.Mutex
	seen map[updatesstore.Event]int
}

func (e *events) add(event updatesstore.Event) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.seen == nil {
		e.seen = make(map[updatesstore.Event]int)
	}
	e.seen[event]++
}

func (e *events) count(event updatesstore.Event) int {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.seen[event]
}

// bench is one test's store on the shared server, under its own key namespace.
type bench struct {
	t         *testing.T
	redis     *redisx.Client
	namespace string
	github    *lister
	events    *events
	lists     *updatesstore.ReleaseLists
	pointers  *updatesstore.PointerCache
}

func newBench(t *testing.T) *bench {
	t.Helper()
	return newBenchOn(t, redistest.Open(t, os.Getenv))
}

func newBenchOn(t *testing.T, redis *redisx.Client) *bench {
	t.Helper()
	b := &bench{t: t, redis: redis, namespace: redistest.Unique(t, "updatesstore-") + ":", github: &lister{}, events: &events{}}
	lists, err := updatesstore.NewReleaseLists(redis, b.github, clock.Fixed{T: now}, b.namespace, func(_ updates.Feed, e updatesstore.Event) {
		b.events.add(e)
	})
	if err != nil {
		t.Fatal(err)
	}
	pointers, err := updatesstore.NewPointerCache(redis, clock.Fixed{T: now}, b.namespace, b.events.add)
	if err != nil {
		t.Fatal(err)
	}
	b.lists, b.pointers = lists, pointers
	return b
}

// key is the Redis key of a cache path in this bench's namespace, built the way Python does.
func (b *bench) key(path string) string {
	return "cache:" + base64.StdEncoding.EncodeToString([]byte(b.namespace+path))
}

func (b *bench) seed(path, payload string) {
	b.t.Helper()
	if _, err := b.redis.Do(context.Background(), "SET", b.key(path), payload, "EX", "600"); err != nil {
		b.t.Fatal(err)
	}
}

func (b *bench) value(path string) (string, bool) {
	b.t.Helper()
	value, ok, err := b.redis.Get(context.Background(), b.key(path))
	if err != nil {
		b.t.Fatal(err)
	}
	return value, ok
}

func (b *bench) ttl(path string) time.Duration {
	b.t.Helper()
	reply, err := b.redis.Do(context.Background(), "TTL", b.key(path))
	if err != nil {
		b.t.Fatal(err)
	}
	return time.Duration(reply.Int) * time.Second
}

// wantTTL checks a key expires within its lifetime and has not lost more than a minute of it.
func (b *bench) wantTTL(path string, lifetime time.Duration) {
	b.t.Helper()
	if got := b.ttl(path); got > lifetime || got < lifetime-time.Minute {
		b.t.Errorf("%s expires in %v, want about %v", path, got, lifetime)
	}
}

func (b *bench) wantAbsent(path string) {
	b.t.Helper()
	if value, ok := b.value(path); ok {
		b.t.Errorf("%s holds %q, want no key", path, value)
	}
}

func (b *bench) load(feed updates.Feed) (updatesstore.Loaded, error) {
	return b.lists.Read(context.Background(), live{}, feed)
}

func release(tag string) json.RawMessage {
	return json.RawMessage(`{"tag_name":"` + tag + `","draft":false,"prerelease":false,"published_at":"2026-12-01T10:00:00Z",` +
		`"body":"notes","html_url":"https://example.test/` + tag + `",` +
		`"assets":[{"name":"a.zip","browser_download_url":"https://example.test/a.zip","size":7}]}`)
}

func tags(releases []rules.Release) []string {
	out := []string{}
	for _, r := range releases {
		out = append(out, r.Tag)
	}
	return out
}

func sameTags(got []rules.Release, want ...string) bool {
	have := tags(got)
	if len(have) != len(want) {
		return false
	}
	for i := range want {
		if have[i] != want[i] {
			return false
		}
	}
	return true
}

func fixture(t *testing.T, name string) string {
	t.Helper()
	data, err := os.ReadFile("testdata/" + name)
	if err != nil {
		t.Fatal(err)
	}
	return string(data)
}

func manifest(t *testing.T, edit func(map[string]any)) rules.Manifest {
	t.Helper()
	decoder := json.NewDecoder(bytesReader(fixture(t, "manifest.json")))
	decoder.UseNumber()
	var raw map[string]any
	if err := decoder.Decode(&raw); err != nil {
		t.Fatal(err)
	}
	if edit != nil {
		edit(raw)
	}
	m, refusal := rules.ValidateManifest(raw)
	if refusal != nil {
		t.Fatalf("fixture manifest refused: %v", refusal)
	}
	return m
}

var errEnded = errors.New("request ended")

var fixed = clock.Fixed{T: now}

func number(text string) json.Number { return json.Number(text) }
