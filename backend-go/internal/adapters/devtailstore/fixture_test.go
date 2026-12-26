package devtailstore

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

const (
	owner  = "devtail-test-owner"
	keys   = "/v1/dev/keys"
	create = "POST"
	remove = "DELETE"
)

type gate struct{ docs *docstore.Store }

func (g gate) Status(ctx context.Context, uid string) (apix.Marker, error) {
	d, err := g.docs.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: d != nil, Status: d["wipe_status"]}, err
}

type fixture struct {
	user string
	b    docstoretest.Bench
	s    *Store
	h    http.Handler
}

func openFixture(t *testing.T) *fixture {
	t.Helper()
	b := docstoretest.Open(t)
	store := &Store{Docs: b.Store, Redis: redistest.Open(t, os.Getenv), Clock: clock.Fixed{T: time.Date(2026, 10, 13, 1, 2, 3, 0, time.UTC)}, Generate: Generate}
	unit := devtail.Unit(store, func(context.Context, apix.Call, apix.Input) *apix.Error { return nil })
	kit := apitest.Open(t, unit, apitest.Deps{Gate: gate{b.Store}, Limiter: apitest.Unlimited{}})
	return &fixture{b: b, s: store, h: kit.Handler(), user: owner}
}
func (f *fixture) request(t *testing.T, method, path, body string, status int) doc {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))

	req.Header.Set("Authorization", apitest.Bearer(f.user))
	req.Header.Set("Content-Type", "application/json")
	rr := httptest.NewRecorder()
	f.h.ServeHTTP(rr, req)
	if rr.Code != status {
		t.Fatalf("%s %s got %d want %d: %.200s", method, path, rr.Code, status, rr.Body.String())
	}
	if status == 204 {
		if rr.Body.Len() != 0 {
			t.Fatal("unexpected body")
		}
		return doc{}
	}
	var d doc
	if err := json.Unmarshal(rr.Body.Bytes(), &d); err != nil {
		t.Fatal(err)
	}
	return d
}

func (f *fixture) get(t *testing.T, path string) doc {
	t.Helper()
	snap, err := f.b.Raw.Doc(path).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	return snap.Data()
}

func (f *fixture) memoryKey(t *testing.T) string {
	t.Helper()
	d := f.request(t, create, keys, `{"name":"memory","scopes":["memories:write","memories:read"]}`, 200)
	id := text(d["id"])
	return id
}
func text(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}
func grantKeys(d doc) doc {
	return nested(d, "grants", "developer_api", "apps", "developer_api", "keys")
}
func render(v any) string { return fmt.Sprint(v) }
