package usagequotastore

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
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// owner matches scripts/parity/usage_quota_oracle.py, which recorded testdata/quota.json.
const (
	owner = "uid-usage-quota"
	path  = "/v1/users/me/usage-quota"
)

type recorded struct {
	Name   string                    `json:"name"`
	User   map[string]any            `json:"user"`
	Usage  map[string]map[string]any `json:"usage"`
	Status int                       `json:"status"`
	Body   json.RawMessage           `json:"body"`
	Reads  int                       `json:"python_reads"`
}

// gate reads the stored marker, as the shell's deletion gate answers for a Firestore marker.
type gate struct{ b docstoretest.Bench }

func (g gate) Status(ctx context.Context, id string) (apix.Marker, error) {
	d, err := g.b.Store.ReadDeletionMarker(ctx, id)
	return apix.Marker{Exists: d != nil, Status: d["wipe_status"]}, err
}

type fixture struct {
	b       docstoretest.Bench
	h       http.Handler
	reads   *int
	refused *int
}

// setup mounts the unit on a store that counts billed reads. The SDK's automatic emulator
// connection bypasses the accounting interceptors, so the store dials the emulator directly.
func setup(t *testing.T, now time.Time) fixture {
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
	refused := new(int)
	u, err := userstail.UsageQuotaUnit(New(docs, clock.Fixed{T: now}), func() { *refused++ })
	if err != nil {
		t.Fatal(err)
	}
	return fixture{b, apitest.Open(t, u, apitest.Deps{Gate: gate{b}, Limiter: apitest.Unlimited{}}).Handler(), reads, refused}
}

func (f fixture) get(t *testing.T, headers map[string]string) (int, []byte) {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	req.Header.Set("Authorization", apitest.Bearer(owner))
	req.Header.Set("X-App-Platform", "macos")
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	f.h.ServeHTTP(w, req)
	return w.Code, w.Body.Bytes()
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

// TestQuotaParity replays every answer Python recorded: status, body (numbers compared as
// written, so 30.0 is not 30) and Firestore reads. Python's count includes is_byok_active's
// user read, uncached in the oracle and served from the 60 s subscription cache in prod;
// Go reads no BYOK state (X-BYOK-* requests stay on Python), so Go bills one fewer.
func TestQuotaParity(t *testing.T) {
	data, err := os.ReadFile("testdata/quota.json")
	if err != nil {
		t.Fatal(err)
	}
	var file struct {
		Now   time.Time  `json:"now"`
		Cases []recorded `json:"cases"`
	}
	if err = json.Unmarshal(data, &file); err != nil {
		t.Fatal(err)
	}
	for _, c := range file.Cases {
		t.Run(c.Name, func(t *testing.T) {
			f := setup(t, file.Now)
			if c.User != nil {
				f.put(t, "users/"+owner, typed(t, c.User))
			}
			for id, doc := range c.Usage {
				f.put(t, "users/"+owner+"/llm_usage/"+id, typed(t, doc))
			}
			*f.reads = 0
			status, body := f.get(t, nil)
			if status != c.Status {
				t.Fatalf("status %d %s, Python %d", status, body, c.Status)
			}
			if c.Status == 200 && !sameJSON(t, body, c.Body) {
				t.Fatalf("body %s, Python %s", body, c.Body)
			}
			if c.Status == 500 && string(body) != "Internal Server Error" {
				t.Fatalf("500 body %q", body)
			}
			if *f.reads != c.Reads-1 {
				t.Fatalf("Go billed %d reads, Python %d (one of them the cached BYOK read)", *f.reads, c.Reads)
			}
		})
	}
}

// TestQuotaGates matches get_current_user_uid: no credential is 401 and a deleting
// account is 403. The route has no 404 form.
func TestQuotaGates(t *testing.T) {
	f := setup(t, time.Date(2026, 12, 15, 12, 0, 0, 0, time.UTC))
	// Every header Python's BYOKMiddleware reads is refused (503, counted) before any
	// Firestore read; an empty one changes nothing in Python and is served.
	for i, h := range userstail.BYOKHeaders() {
		*f.reads = 0
		if status, body := f.get(t, map[string]string{h: "sk-test"}); status != 503 || *f.refused != i+1 || *f.reads != 0 {
			t.Fatal(h, status, string(body), *f.refused, *f.reads)
		}
	}
	if status, body := f.get(t, map[string]string{"X-BYOK-Anthropic": ""}); status != 200 || *f.refused != len(userstail.BYOKHeaders()) {
		t.Fatal(status, string(body))
	}
	if status, _ := f.get(t, map[string]string{"Authorization": ""}); status != 401 {
		t.Fatal(status)
	}
	f.b.Mark(t, owner, map[string]any{"wipe_status": "pending_deletion"})
	if status, body := f.get(t, nil); status != 403 {
		t.Fatal(status, string(body))
	}
}

// TestCatalogMatchesPython pins the six chat rows to backend/config/plan_catalog.json.
func TestCatalogMatchesPython(t *testing.T) {
	data, err := os.ReadFile("../../../../backend/config/plan_catalog.json")
	if err != nil {
		t.Fatal(err)
	}
	var py struct {
		Plans []struct {
			ID          string `json:"id"`
			DisplayName string `json:"display_name"`
			Allocations struct {
				Chat struct {
					Unit  string `json:"unit"`
					Limit struct {
						Kind  string `json:"kind"`
						Value int64  `json:"value"`
					} `json:"limit"`
					Exhaustion struct {
						Kind string `json:"kind"`
					} `json:"exhaustion"`
				} `json:"chat"`
			} `json:"allocations"`
		} `json:"plans"`
	}
	if err = json.Unmarshal(data, &py); err != nil {
		t.Fatal(err)
	}
	if len(py.Plans) != 6 {
		t.Fatalf("Python has %d plans, Go %d", len(py.Plans), 6)
	}
	for _, p := range py.Plans {
		chat := p.Allocations.Chat
		want := plan{p.DisplayName, chat.Unit == "usd_cent", chat.Limit.Value, chat.Exhaustion.Kind == "overage"}
		got, known := catalog(p.ID)
		if !known || got != want || chat.Limit.Kind != "finite" || chat.Unit != "usd_cent" && chat.Unit != "question" {
			t.Errorf("%s: Go %+v, Python %+v", p.ID, got, chat)
		}
	}
}

// typed turns recorded JSON into Firestore values: whole numbers written without a point
// are int64, {"$time": ...} is a timestamp.
func typed(t *testing.T, v map[string]any) map[string]any {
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
	convert(t, out)
	return out
}

func convert(t *testing.T, v any) any {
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
			x[k] = convert(t, e)
		}
	case []any:
		for i, e := range x {
			x[i] = convert(t, e)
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

// sameJSON compares two bodies with numbers kept as written.
func sameJSON(t *testing.T, a, b []byte) bool {
	t.Helper()
	return bytes.Equal(canonical(t, a), canonical(t, b))
}

func canonical(t *testing.T, raw []byte) []byte {
	t.Helper()
	d := json.NewDecoder(bytes.NewReader(raw))
	d.UseNumber()
	var v any
	if err := d.Decode(&v); err != nil {
		t.Fatal(err)
	}
	out, err := json.Marshal(v)
	if err != nil {
		t.Fatal(err)
	}
	return out
}
