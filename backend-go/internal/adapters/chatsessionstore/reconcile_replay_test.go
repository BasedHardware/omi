package chatsessionstore

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// oracleSecret is the ENCRYPTION_SECRET scripts/parity/reconcile_oracle.py runs with.
const oracleSecret = "oracle-secret-0123456789abcdef0123456789"

type replayCache struct {
	entries map[string][2]any
	puts    [][3]any
}

func (c *replayCache) Get(_ context.Context, key string) (string, time.Duration, error) {
	e, ok := c.entries[key]
	if !ok {
		return "", 0, nil
	}
	url, urlOK := e[0].(string)
	ttl, ttlOK := e[1].(json.Number)
	seconds, err := ttl.Int64()
	if !urlOK || !ttlOK || err != nil {
		return "", 0, fmt.Errorf("cache entry %v", e)
	}
	return url, time.Duration(seconds) * time.Second, nil
}

func (c *replayCache) Put(_ context.Context, key, url string, lifetime time.Duration) error {
	c.puts = append(c.puts, [3]any{key, url, int64(lifetime / time.Second)})
	return nil
}

// TestReconcileReplay replays every answer Python recorded: status, body, the signed URL
// cache writes, and billed Firestore reads, which Go may exceed only by ReadTenant's deletion
// fence read.
func TestReconcileReplay(t *testing.T) {
	raw, err := os.ReadFile("testdata/reconcile.json")
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Owner  string `json:"owner"`
		Bucket string `json:"bucket"`
		Cases  []struct {
			Name     string            `json:"name"`
			Path     string            `json:"path"`
			Repeat   int               `json:"repeat"`
			Prefix   map[string]any    `json:"prefix"`
			Messages []map[string]any  `json:"messages"`
			Cache    map[string][2]any `json:"cache"`
			Status   int               `json:"status"`
			Body     json.RawMessage   `json:"body"`
			Writes   [][3]any          `json:"cache_writes"`
			Reads    int               `json:"python_reads"`
		} `json:"cases"`
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	if err = d.Decode(&file); err != nil {
		t.Fatal(err)
	}
	codec := crypt.New(oracleSecret)
	for _, c := range file.Cases {
		t.Run(c.Name, func(t *testing.T) {
			b, docs, reads := countedStore(t)
			if c.Repeat > 0 {
				seedHistoryPrefix(t, b, codec, file.Owner, c.Prefix, c.Repeat)
			}
			for _, m := range c.Messages {
				row, rowOK := replayValue(t, codec, file.Owner, m).(map[string]any)
				id, idOK := m["id"].(string)
				if !rowOK || !idOK {
					t.Fatalf("seed message %v", m)
				}
				if _, err := b.Raw.Doc("users/"+file.Owner+"/messages/"+id).Set(t.Context(), row); err != nil {
					t.Fatal(err)
				}
			}
			cache := &replayCache{entries: c.Cache, puts: [][3]any{}}
			store := New(docs, clock.System{}, func() string { return "id" }, &codec).WithThumbnails(&Thumbnails{
				Bucket: file.Bucket, Cache: cache,
				Sign: func(_ context.Context, bucket, path string) (string, error) {
					return "signed:" + bucket + "/" + path, nil
				},
			})
			kit := apitest.Open(t, chatsessions.Unit(store, store), apitest.Deps{Gate: emulatorGate{b.Store}, Limiter: apitest.Unlimited{}})
			*reads = 0
			path := c.Path
			if path == "" {
				path = "/v2/desktop/messages/reconcile"
			}
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
			req.Header.Set("Authorization", "Bearer "+apitest.TestAdminKey+file.Owner)
			out := httptest.NewRecorder()
			kit.Handler().ServeHTTP(out, req)
			if out.Code != c.Status || !sameWire(out.Body.Bytes(), c.Body) {
				t.Fatalf("Go %d %s\nPython %d %s", out.Code, out.Body, c.Status, c.Body)
			}
			if got, want := wire(t, cache.puts), wire(t, c.Writes); got != want {
				t.Fatalf("cache writes: Go %s, Python %s", got, want)
			}
			t.Logf("reads Python %d, Go %d", c.Reads, *reads)
			if *reads > c.Reads+deletionFenceReads {
				t.Fatalf("Go billed %d reads, Python %d", *reads, c.Reads)
			}
		})
	}
}

// deletionFenceReads is ReadTenant's marker read; Python's gate is the Redis-cached marker
// apid's shell also reads.
const deletionFenceReads = 1

// countedStore opens a store on the emulator that counts billed reads. The SDK's automatic
// emulator connection bypasses the accounting interceptors, so it dials the emulator directly.
func countedStore(t *testing.T) (docstoretest.Bench, *docstore.Store, *int) {
	t.Helper()
	b := docstoretest.Open(t)
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	reads := new(int)
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: strings.Split(b.Raw.Doc("users/x").Path, "/")[1], Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, n int) { *reads += n },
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
	return b, docs, reads
}

// replayValue turns the oracle's JSON into stored values: {"$ts": ...} is a timestamp, a
// number keeps its int or float type, and "ENCRYPT:" text is sealed for the owner.
func replayValue(t *testing.T, codec crypt.Codec, uid string, v any) any {
	t.Helper()
	switch x := v.(type) {
	case map[string]any:
		if at, ok := x["$ts"].(string); ok && len(x) == 1 {
			stamp, err := time.Parse(time.RFC3339Nano, at)
			if err != nil {
				t.Fatal(err)
			}
			return stamp
		}
		out := make(map[string]any, len(x))
		for k, e := range x {
			out[k] = replayValue(t, codec, uid, e)
		}
		return out
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = replayValue(t, codec, uid, e)
		}
		return out
	case json.Number:
		if n, err := x.Int64(); err == nil && !strings.ContainsAny(x.String(), ".eE") {
			return n
		}
		f, err := x.Float64()
		if err != nil {
			t.Fatal(err)
		}
		return f
	case string:
		if plain, ok := strings.CutPrefix(x, "ENCRYPT:"); ok {
			sealed, err := codec.Seal(uid, []byte(plain))
			if err != nil {
				t.Fatal(err)
			}
			return sealed
		}
	}
	return v
}

func wire(t *testing.T, v any) string {
	t.Helper()
	b, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func sameWire(got, want []byte) bool {
	var a, b any
	da, db := json.NewDecoder(bytes.NewReader(got)), json.NewDecoder(bytes.NewReader(want))
	da.UseNumber()
	db.UseNumber()
	if da.Decode(&a) != nil || db.Decode(&b) != nil {
		return false
	}
	ca, errA := json.Marshal(a)
	cb, errB := json.Marshal(b)
	return errA == nil && errB == nil && bytes.Equal(ca, cb)
}

func seedHistoryPrefix(t *testing.T, b docstoretest.Bench, codec crypt.Codec, owner string, prefix map[string]any, count int) {
	t.Helper()
	if count > maxScanRows {
		t.Fatal("prefix exceeds the scan cap")
	}
	batch := b.Raw.BulkWriter(t.Context())
	defer batch.End()
	for i := range count {
		row, ok := replayValue(t, codec, owner, prefix).(map[string]any)
		if !ok {
			t.Fatal("invalid prefix")
		}
		id := fmt.Sprintf("prefix-%d", i)
		row["id"] = id
		if _, err := batch.Set(b.Raw.Doc("users/"+owner+"/messages/"+id), row); err != nil {
			t.Fatal(err)
		}
	}
}
