package main

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/conformance/batchstub"
)

func TestProtocolRejectsOutOfSequenceRequests(t *testing.T) {
	t.Parallel()
	handler := (&protocol{}).routes()
	for _, tc := range []struct {
		method, path, body string
		want               int
	}{
		{"GET", "checkpoint", "", http.StatusConflict},
		{"GET", "final", "", http.StatusConflict},
		{"POST", "step", `{"step":{"do":"checkpoint"}} {}`, http.StatusBadRequest},
		{"POST", "step", `{"step":{"do":"checkpoint"}}`, http.StatusUnprocessableEntity},
		{"POST", "step", `{"step":{"do":"init"}}`, http.StatusBadRequest},
	} {
		w := httptest.NewRecorder()
		req := httptest.NewRequestWithContext(t.Context(), tc.method, "/replay/v1/"+tc.path, bytes.NewBufferString(tc.body))
		handler.ServeHTTP(w, req)
		if w.Code != tc.want {
			t.Errorf("%s %s: got %d, want %d", tc.method, tc.path, w.Code, tc.want)
		}
	}
}

func TestDatabaseRejectsNonLocalAndAlternateEndpoints(t *testing.T) {
	t.Parallel()
	for _, uri := range []string{
		"postgres://postgres@127.0.0.2:5444/postgres?sslmode=disable",
		"postgres://postgres@192.0.2.1:5444/postgres?sslmode=disable",
		"postgres://postgres@127.0.0.1:5444/postgres?sslmode=disable&host=192.0.2.1",
	} {
		if _, err := localDatabase(uri); err == nil {
			t.Error("accepted a non-replay database")
		}
	}
}

func TestReplayResult(t *testing.T) {
	t.Parallel()
	p := &protocol{}
	if p.result() == nil {
		t.Fatal("shutdown before init reported success")
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	req := httptest.NewRequestWithContext(ctx, http.MethodPost, "/replay/v1/step", bytes.NewBufferString(`{"step":{"do":"checkpoint"}}`))
	p.routes().ServeHTTP(httptest.NewRecorder(), req)
	if p.failed {
		t.Fatal("canceled step poisoned replay")
	}
	p.routes().ServeHTTP(httptest.NewRecorder(), httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/replay/v1/step", bytes.NewBufferString(`{"step":{"do":"checkpoint"}}`)))
	if p.result() == nil {
		t.Fatal("failed step reported success")
	}
	p = &protocol{initialized: true}
	if p.result() == nil {
		t.Fatal("partial replay reported success")
	}
	p.quiet = []byte("{}")
	if err := p.result(); err != nil {
		t.Fatal(err)
	}
}

func TestReplayRejectsOversizedFixtures(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	name := filepath.Join(dir, "silence-v1.json")
	replayOK(t, os.WriteFile(name, make([]byte, 64<<10+1), 0o600))
	if _, err := loadFixture(dir, "silence-v1"); err == nil || err.Error() != "invalid fixture size or type" {
		t.Fatalf("expected size refusal before hashing: %v", err)
	}
	if err := (&sessionReplay{}).seedTarget(t.Context(), batchstub.SessionInput{}); err == nil {
		t.Fatal("accepted target without captures")
	}
}
