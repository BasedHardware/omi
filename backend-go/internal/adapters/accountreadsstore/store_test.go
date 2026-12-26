package accountreadsstore

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// owner matches scripts/parity/account_reads_oracle.py, which recorded testdata/.
const owner = "uid-account-reads"

// recorded is one reply Python gave for stored documents (account_reads_oracle.py).
type recorded struct {
	Name    string            `json:"name"`
	Doc     map[string]any    `json:"doc"`
	Marker  map[string]any    `json:"marker"`
	Held    map[string]any    `json:"held"`
	Backlog map[string]any    `json:"backlog"`
	Headers map[string]string `json:"headers"`
	Status  int               `json:"status"`
	Body    any               `json:"body"`
}

type gate struct{ b docstoretest.Bench }

func (g gate) Status(ctx context.Context, id string) (apix.Marker, error) {
	d, err := g.b.Store.ReadDeletionMarker(ctx, id)
	return apix.Marker{Exists: d != nil, Status: d["wipe_status"]}, err
}

type fixture struct {
	b       docstoretest.Bench
	handler http.Handler
}

func setup(t *testing.T) fixture {
	t.Helper()
	b := docstoretest.Open(t)
	s := New(b.Store)
	u, err := userstail.AccountReadsUnit(userstail.AccountReadsPorts{Control: s, Deletion: s, GraceDays: 14})
	if err != nil {
		t.Fatal(err)
	}
	return fixture{b, apitest.Open(t, u, apitest.Deps{Gate: gate{b}, Limiter: apitest.Unlimited{}}).Handler()}
}

func (f fixture) get(t *testing.T, path string, headers map[string]string) (int, any) {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	req.Header.Set("Authorization", apitest.Bearer(owner))
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	f.handler.ServeHTTP(w, req)
	var body any
	if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil && w.Code != 500 {
		t.Fatalf("%s: %d %q", path, w.Code, w.Body)
	}
	return w.Code, body
}

// load reads recorded cases with their stored documents typed as Firestore returns them.
func load(t *testing.T, name string) []recorded {
	t.Helper()
	data, err := os.ReadFile("testdata/" + name)
	if err != nil {
		t.Fatal(err)
	}
	var rows []recorded
	if err = json.Unmarshal(data, &rows); err != nil {
		t.Fatal(err)
	}
	for i := range rows {
		r := &rows[i]
		for _, doc := range []*map[string]any{&r.Doc, &r.Marker, &r.Held, &r.Backlog} {
			d := json.NewDecoder(bytes.NewReader(mustJSON(t, *doc)))
			d.UseNumber()
			if err = d.Decode(doc); err != nil {
				t.Fatal(err)
			}
			typed(t, *doc) // a stored document is a map, converted in place
		}
	}
	return rows
}

// typed keeps integers as int64 and turns {"$time": ...} into a timestamp.
func typed(t *testing.T, v any) any {
	t.Helper()
	switch x := v.(type) {
	case map[string]any:
		if at, ok := x["$time"].(string); ok && len(x) == 1 {
			stamp, err := time.Parse(time.RFC3339Nano, at)
			if err != nil {
				t.Fatal(err)
			}
			return stamp
		}
		for k, e := range x {
			x[k] = typed(t, e)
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

// same compares decoded JSON bodies; encoding/json writes map keys sorted.
func same(t *testing.T, a, b any) bool {
	t.Helper()
	return bytes.Equal(mustJSON(t, a), mustJSON(t, b))
}

func mustJSON(t *testing.T, v any) []byte {
	t.Helper()
	data, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func (f fixture) put(t *testing.T, path string, doc map[string]any) {
	t.Helper()
	ref := f.b.Raw.Doc(path)
	var err error
	if doc == nil {
		_, err = ref.Delete(t.Context())
	} else {
		_, err = ref.Set(t.Context(), doc)
	}
	if err != nil {
		t.Fatal(err)
	}
}

// TestControlParity replays Python's recorded projection of each stored cutover document.
func TestControlParity(t *testing.T) {
	f := setup(t)
	for _, c := range load(t, "control.json") {
		f.put(t, "users/"+owner+"/account_cutover/state", c.Doc)
		status, body := f.get(t, "/v1/account/cutover/control", c.Headers)
		if status != c.Status || !same(t, body, c.Body) {
			t.Errorf("%s: got %d %s, Python %d %s", c.Name, status, mustJSON(t, body), c.Status, mustJSON(t, c.Body))
		}
	}
}

// TestControlGates matches Python's get_current_user_uid: no credential is 401, and a
// deleting account is 403 while a migrating (cutover-fenced) one still reads its control.
func TestControlGates(t *testing.T) {
	f := setup(t)
	const path = "/v1/account/cutover/control"
	if status, _ := f.get(t, path, map[string]string{"Authorization": ""}); status != 401 {
		t.Fatal(status)
	}
	f.put(t, "users/"+owner+"/account_cutover/state", map[string]any{"uid": owner, "state": "migrating"})
	if status, body := f.get(t, path, nil); status != 200 || !strings.Contains(string(mustJSON(t, body)), `"client_action":"migration_maintenance"`) {
		t.Fatal(status, body)
	}
	f.b.Mark(t, owner, map[string]any{"wipe_status": "pending_deletion"})
	status, body := f.get(t, path, nil)
	want := map[string]any{"detail": map[string]any{"code": "account_pending_deletion", "status": "pending_deletion", "retryable": false}}
	if status != 403 || !same(t, body, want) {
		t.Fatal(status, body)
	}
	// The unit mounts only its own routes; usage-quota stays on Python.
	if status, _ := f.get(t, "/v1/users/me/usage-quota", nil); status != 404 {
		t.Fatal(status)
	}
}

// TestDeletionParity replays Python's recorded status for each stored marker and summary,
// including markers that close every other route: the route declares GateOpen.
func TestDeletionParity(t *testing.T) {
	f := setup(t)
	for _, c := range load(t, "deletion.json") {
		f.put(t, "account_deletions/"+owner, c.Marker)
		f.put(t, "users/"+owner+"/stt_cap_hold_summary/current", c.Held)
		f.put(t, "users/"+owner+"/processing_backlog/current", c.Backlog)
		status, body := f.get(t, "/v1/users/deletion-status", nil)
		if status != c.Status || c.Status != 500 && !same(t, body, c.Body) {
			t.Errorf("%s: got %d %s, Python %d %s", c.Name, status, mustJSON(t, body), c.Status, mustJSON(t, c.Body))
		}
	}
	if status, _ := f.get(t, "/v1/users/deletion-status", map[string]string{"Authorization": ""}); status != 401 {
		t.Fatal(status)
	}
}

func TestDeletionStatusHTTPParity(t *testing.T) {
	raw, err := os.ReadFile("../../../parity/port_goldens/deletion_status.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Timestamp bool                      `json:"timestamp"`
		Name      string                    `json:"name"`
		Seed      map[string]map[string]any `json:"seed"`
		Status    int                       `json:"status"`
		Body      any                       `json:"body"`
		Media     string                    `json:"media"`
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if err = dec.Decode(&cases); err != nil {
		t.Fatal(err)
	}
	for _, c := range cases {
		t.Run(c.Name, func(t *testing.T) {
			f := setup(t)
			for key, d := range c.Seed {
				typed(t, d)
				if raw, ok := d["wipe_due_at"].(string); ok && c.Timestamp {
					due, e := time.Parse(time.RFC3339Nano, raw)
					if e != nil {
						t.Fatal(e)
					}
					d["wipe_due_at"] = due
				}
				f.put(t, key, d)
			}
			req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/users/deletion-status", nil)
			if c.Name != "missing auth" {
				req.Header.Set("Authorization", apitest.Bearer("uid-test-purge"))
			}
			w := httptest.NewRecorder()
			f.handler.ServeHTTP(w, req)
			var got any
			reply := json.NewDecoder(w.Body)
			reply.UseNumber()
			if e := reply.Decode(&got); e != nil {
				t.Fatal(e)
			}
			if w.Code != c.Status || !same(t, got, c.Body) || w.Header().Get("Content-Type") != c.Media {
				t.Fatalf("Go %d %s, Python %d %s", w.Code, mustJSON(t, got), c.Status, mustJSON(t, c.Body))
			}
		})
	}
}
