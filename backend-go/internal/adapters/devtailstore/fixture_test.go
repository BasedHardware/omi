package devtailstore

import (
	"context"
	"encoding/json"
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
	owner         = "devtail-test-owner"
	keys          = "/v1/dev/keys"
	base          = "/v1/dev/user/"
	memories      = base + "memories"
	actions       = base + "action-items"
	conversations = base + "conversations"
	goalPath      = base + "goals"
	due           = "2026-10-13T01:02:03Z"
)

type gate struct{ docs *docstore.Store }

func (g gate) Status(ctx context.Context, uid string) (apix.Marker, error) {
	d, err := g.docs.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: d != nil, Status: d["wipe_status"]}, err
}

type fixture struct {
	b                       docstoretest.Bench
	s                       *Store
	h                       http.Handler
	principal               apix.Principal
	user                    string
	results                 Results
	reminders               []Reminder
	cleaned                 []string
	captured                int
	public                  bool
	key                     string
	effectErr               error
	capturedIDs, operations []string
}

func openFixture(t *testing.T) *fixture {
	t.Helper()
	redis := redistest.Open(t, os.Getenv)
	b := docstoretest.Open(t)
	f := &fixture{b: b, user: owner, principal: apix.Principal{Class: apix.AuthDevAPIKey,
		Tenant:  owner,
		RateKey: redistest.Unique(t, "dev:"),
		Scopes:  strings.Fields("goals:write memories:read memories:write conversations:write conversations:read action_items:write")}}
	f.s = &Store{Docs: b.Store, Redis: redis, Clock: clock.Fixed{T: time.Date(2026, 10, 13, 1, 2, 3, 0, time.UTC)}, Objects: f, Index: f, Notifications: f, Memories: f}
	auth := make(apix.Authenticators)
	auth[apix.AuthDevAPIKey] = f
	kit := apitest.Open(t, devtail.Unit(f.s), apitest.Deps{Gate: gate{b.Store}, Limiter: apitest.Unlimited{}, Auth: auth})
	f.h = kit.Handler()
	return f
}

func (f *fixture) Authenticate(context.Context, apix.AuthClass, apix.Input) (apix.Principal, *apix.Error) {
	return f.principal, nil
}
func (f *fixture) Search(context.Context, apix.Call, string, devtail.Search) (Results, error) {
	return f.results, nil
}
func (f *fixture) DeleteConversation(_ context.Context, _ apix.Call, op, id string) error {
	f.cleaned = append(f.cleaned, "summary"+id+op)
	return f.effectErr
}
func (f *fixture) DeleteTranscriptChunks(_ context.Context, _ apix.Call, op, id string) error {
	f.cleaned = append(f.cleaned, "chunks"+id+op)
	return nil
}
func (f *fixture) DeleteEvidence(_ context.Context, _ apix.Call, op, id string) error {
	f.cleaned = append(f.cleaned, "objects"+id+op)
	return nil
}
func (f *fixture) Sync(_ context.Context, _ apix.Call, op string, r Reminder) error {
	f.reminders = append(f.reminders, r)
	f.operations = append(f.operations, op)
	return f.effectErr
}
func (f *fixture) Category(context.Context, apix.Call, string, string) (string, error) {
	return "manual", nil
}
func (f *fixture) Capture(_ context.Context, _ apix.Call, op string, ids []string, public bool) error {
	f.captured += len(ids)
	f.public = public
	f.operations = append(f.operations, op)
	f.capturedIDs = append(f.capturedIDs, ids...)
	return f.effectErr
}

func (f *fixture) request(t *testing.T, method, path, body string, status int) doc {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), method, path, strings.NewReader(body))
	req.Header.Set("Idempotency-Key", f.key)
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

func (f *fixture) seed(t *testing.T, path string, d doc) {
	t.Helper()
	if _, err := f.b.Raw.Doc("users/"+owner+"/"+path).Set(t.Context(), d); err != nil {
		t.Fatal(err)
	}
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
	f.principal.RateKey = "dev:" + owner + ":developer_api:" + id
	return id
}
