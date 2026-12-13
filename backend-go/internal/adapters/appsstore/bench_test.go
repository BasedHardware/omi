package appsstore_test

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// The shared catalog cache keys, as Python derives them.
const (
	publicKey       = "cache:public_approved_apps:v3:zlib"
	legacyPublicKey = "cache:Z2V0X3B1YmxpY19hcHByb3ZlZF9hcHBzX2RhdGE6djI="
	popularKey      = "cache:Z2V0X3BvcHVsYXJfYXBwc19kYXRhOnYy"
)

// stepClock is a clock the test moves.
type stepClock struct {
	mu  sync.Mutex
	now time.Time
}

func (c *stepClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.now
}

func (c *stepClock) After(time.Duration) <-chan time.Time {
	fired := make(chan time.Time, 1)
	fired <- c.Now()
	return fired
}

func (c *stepClock) advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.now = c.now.Add(d)
}

// bench is one test's adapter on its own Firestore project, with every Firestore read
// counted. ns makes the test's app and user ids unique on the shared Redis server.
type bench struct {
	t     *testing.T
	store *appsstore.Store
	docs  *docstore.Store
	redis *redisx.Client
	clock *stepClock
	reads *atomic.Int64
	ns    string
}

// open returns a bench for a test that may run in parallel. Its read counter stays at zero:
// with the emulator variable set the Firestore SDK ignores the store's interceptors.
func open(t *testing.T) bench {
	t.Helper()
	return openOn(t, emulatorHost(t))
}

// openSerial returns a bench whose Firestore reads are counted and which may use the shared
// catalog cache keys. The test must not call t.Parallel: the bench clears the emulator
// variable for the test, so the store connects by its explicit endpoint, and it starts and
// ends with the shared keys absent.
func openSerial(t *testing.T) bench {
	t.Helper()
	host := emulatorHost(t)
	t.Setenv(docstoretest.HostEnv, "")
	b := openOn(t, host)
	b.do("DEL", publicKey, legacyPublicKey, popularKey)
	t.Cleanup(func() { b.do("DEL", publicKey, legacyPublicKey, popularKey) })
	return b
}

func emulatorHost(t *testing.T) string {
	t.Helper()
	host := os.Getenv(docstoretest.HostEnv)
	if host == "" {
		if os.Getenv(docstoretest.RequiredEnv) == "1" {
			t.Fatalf("%s is not set: this run must not skip Firestore tests", docstoretest.HostEnv)
		}
		t.Skip("no Firestore emulator: run through scripts/with-firestore.sh")
	}
	return host
}

func openOn(t *testing.T, host string) bench {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	suffix := make([]byte, 6)
	if _, err := rand.Read(suffix); err != nil {
		t.Fatal(err)
	}
	reads := &atomic.Int64{}
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: "demo-" + hex.EncodeToString(suffix), Emulator: host},
		docstore.Accounting{
			Enabled: func(context.Context) bool { return true },
			Read:    func(_, _, _ string, count int) { reads.Add(int64(count)) },
			Write:   func(_, _, _ string) {},
		})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	clock := &stepClock{now: time.Date(2026, 12, 10, 21, 0, 0, 0, time.UTC)}
	return bench{t: t, store: appsstore.New(docs, redis, clock), docs: docs, redis: redis, clock: clock, reads: reads,
		ns: redistest.Unique(t, "t")}
}

func (b bench) id(name string) string { return b.ns + "-" + name }

func (b bench) uid(name string) string { return "uid-test-" + b.ns + "-" + name }

func (b bench) call(tenant string) apix.Call { return apitest.CallForTest(b.t, tenant) }

func (b bench) do(args ...string) redisx.Value {
	b.t.Helper()
	// Not the test's context: cleanups run after it has ended.
	value, err := b.redis.Do(context.Background(), args...)
	if err != nil {
		b.t.Fatal(err)
	}
	return value
}

// put writes one document, through a fenced write for a seeding tenant.
func (b bench) put(collection, id string, fields map[string]any, child ...string) {
	b.t.Helper()
	ref, err := docstore.Doc(collection, id, child...)
	if err != nil {
		b.t.Fatal(err)
	}
	seeder := "uid-test-seeder"
	err = b.docs.Fenced(b.t.Context(), b.call(seeder), seeder, func(tx *docstore.Tx) error { return tx.Set(ref, fields) })
	if err != nil {
		b.t.Fatal(err)
	}
}

func (b bench) remove(collection, id string) {
	b.t.Helper()
	ref, err := docstore.Doc(collection, id)
	if err != nil {
		b.t.Fatal(err)
	}
	seeder := "uid-test-seeder"
	err = b.docs.Fenced(b.t.Context(), b.call(seeder), seeder, func(tx *docstore.Tx) error { return tx.Delete(ref) })
	if err != nil {
		b.t.Fatal(err)
	}
}

// app writes an approved public app owned by "owner", changed by change, and returns its id.
func (b bench) app(name string, change func(map[string]any)) string {
	b.t.Helper()
	id := b.id(name)
	fields := map[string]any{
		"id": id, "name": "App " + name, "category": "other", "author": "Author", "description": "About " + name,
		"image": "https://img.example.test/" + name + ".png", "capabilities": []any{"chat"},
		"approved": true, "private": false, "uid": b.uid("owner"),
	}
	if change != nil {
		change(fields)
	}
	b.put("plugins_data", id, fields)
	return id
}

// counted runs fn and returns how many Firestore documents it read.
func (b bench) counted(fn func()) int64 {
	before := b.reads.Load()
	fn()
	return b.reads.Load() - before
}

func appIDs(apps []appscatalog.App) []string {
	ids := make([]string, 0, len(apps))
	for _, app := range apps {
		ids = append(ids, app.ID)
	}
	return ids
}

// handle calls one of the unit's routes over the real adapter.
func (b bench) handle(pattern, tenant string, path, query map[string]string) (string, error) {
	b.t.Helper()
	unit := appscatalog.Unit(appscatalog.Ports{Catalog: b.store, Viewer: b.store, Signals: b.store, Creators: b.store,
		Config: appscatalog.Config{ThumbnailBucket: "thumbs-test"}})
	in := apix.Input{
		Path: func(name string) string { return path[name] },
		Query: func(name string) []string {
			if value, present := query[name]; present {
				return []string{value}
			}
			return nil
		},
		Header: func(string) string { return "" },
	}
	for _, route := range unit.Routes {
		if route.Pattern != pattern {
			continue
		}
		out, err := route.Handle(b.t.Context(), b.call(tenant), in)
		var raw strings.Builder
		encoder := json.NewEncoder(&raw)
		encoder.SetEscapeHTML(false)
		if marshalErr := encoder.Encode(out.Body); marshalErr != nil {
			b.t.Fatal(marshalErr)
		}
		return strings.TrimSuffix(raw.String(), "\n"), err
	}
	b.t.Fatalf("no route %s", pattern)
	return "", nil
}
