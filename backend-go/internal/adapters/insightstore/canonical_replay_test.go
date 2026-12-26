package insightstore

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/insights"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// deletionFenceReads is ReadTenant's marker read.
const deletionFenceReads = 1

type replayCase struct {
	Name   string                    `json:"name"`
	Docs   map[string]map[string]any `json:"docs"`
	Bulk   []replayBulk              `json:"bulk"`
	Query  string                    `json:"query"`
	Status int                       `json:"status"`
	Body   json.RawMessage           `json:"body"`
	State  *string                   `json:"state_header"`
	Reads  int                       `json:"python_reads"`
}

type replayBulk struct {
	Prefix   string         `json:"prefix"`
	Count    int            `json:"count"`
	Start    int            `json:"start"`
	Template map[string]any `json:"template"`
}

// TestCanonicalGraphReplay replays every answer Python recorded with
// scripts/parity/kg_canonical_oracle.py: status, body (cursors byte-equal), the unestablished
// header and billed Firestore reads, which Go must not exceed.
func TestCanonicalGraphReplay(t *testing.T) {
	raw, err := os.ReadFile("testdata/canonical.json")
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Now   time.Time    `json:"now"`
		Owner string       `json:"owner"`
		Cases []replayCase `json:"cases"`
	}
	// Numbers stay as written: Python's 1.0 is a float in Firestore, and a plan hash covers it.
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	if err = d.Decode(&file); err != nil {
		t.Fatal(err)
	}
	for _, c := range file.Cases {
		t.Run(c.Name, func(t *testing.T) {
			h, b, reads := replayFixture(t, file.Now)
			docs := c.expand(file.Now)
			w := b.Raw.BulkWriter(t.Context())
			for path, fields := range docs {
				if _, err := w.Set(b.Raw.Doc("users/"+file.Owner+"/"+path), typedRecord(t, fields)); err != nil {
					t.Fatal(err)
				}
			}
			w.End()
			*reads = 0
			target := "/v1/knowledge-graph/canonical"
			if c.Query != "" {
				target += "?" + c.Query
			}
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, target, nil)
			req.Header.Set("Authorization", apitest.Bearer(file.Owner))
			out := httptest.NewRecorder()
			h.ServeHTTP(out, req)
			state := out.Header().Get("X-Omi-Knowledge-Graph-State")
			if out.Code != c.Status || !sameWire(t, out.Body.Bytes(), c.Body) || (c.State != nil) != (state != "") {
				t.Fatalf("Go %d %s (state %q)\nPython %d %s", out.Code, out.Body, state, c.Status, c.Body)
			}
			// ReadTenant's in-transaction deletion fence is one read Python does not make (its
			// gate is the Redis-cached marker apid's shell also reads). A served page repays it:
			// Python reads the state head twice. An answer that stops at the head does not.
			allowed := c.Reads
			if c.Status != http.StatusOK && c.Reads > 0 {
				allowed += deletionFenceReads
			}
			t.Logf("reads Python %d, Go %d", c.Reads, *reads)
			if *reads > allowed {
				t.Fatalf("Go billed %d reads, Python %d", *reads, c.Reads)
			}
		})
	}
}

func (c replayCase) expand(now time.Time) map[string]map[string]any {
	docs := make(map[string]map[string]any, len(c.Docs))
	maps.Copy(docs, c.Docs)
	for _, bulk := range c.Bulk {
		for i := range bulk.Count {
			id := fmt.Sprintf("%s%05d", bulk.Prefix, i)
			row := maps.Clone(bulk.Template)
			stamp := now.Add(-time.Duration(bulk.Start+i) * time.Second)
			row["memory_id"], row["content"] = id, "Synthetic "+id
			row["updated_at"] = map[string]any{"$ts": stamp.Format(time.RFC3339Nano)}
			docs["memory_items/"+id] = row
		}
	}
	return docs
}

// replayFixture mounts the unit on a store that counts billed reads. The SDK's automatic
// emulator connection bypasses the accounting interceptors, so the store dials it directly.
func replayFixture(t *testing.T, now time.Time) (http.Handler, docstoretest.Bench, *int) {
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
	clk := clock.Fixed{T: now}
	s := New(docs, clk, func() string { return "advice-1" }, "synthetic-cursor-key", 600*time.Second)
	kit, err := apitest.Mount(insights.Unit(s), apitest.Deps{Gate: markerGate{b.Store}, Limiter: apitest.Unlimited{}, Clock: clk})
	if err != nil {
		t.Fatal(err)
	}
	return kit.Handler(), b, reads
}

func typedRecord(t *testing.T, v map[string]any) map[string]any {
	t.Helper()
	raw, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var out map[string]any
	if err = d.Decode(&out); err != nil {
		t.Fatal(err)
	}
	typedValue(t, out)
	return out
}

func typedValue(t *testing.T, v any) any {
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
		for k, e := range x {
			x[k] = typedValue(t, e)
		}
	case []any:
		for i, e := range x {
			x[i] = typedValue(t, e)
		}
	case json.Number:
		if n, err := x.Int64(); err == nil && !strings.ContainsAny(x.String(), ".eE") {
			return n
		}
		f, err := x.Float64()
		if err != nil {
			t.Fatal(err)
		}
		return f
	}
	return v
}

func sameWire(t *testing.T, got, want []byte) bool {
	t.Helper()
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
