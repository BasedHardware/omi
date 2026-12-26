package main

import (
	"bytes"
	"compress/gzip"
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/idtoken"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	ops "github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/supportadminstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type actionCase struct {
	Release  json.RawMessage           `json:"release"`
	Parked   int                       `json:"parked"`
	Released int                       `json:"released"`
	Path     string                    `json:"path"`
	Method   string                    `json:"method"`
	Input    json.RawMessage           `json:"input"`
	Seed     map[string]map[string]any `json:"seed"`
	Status   int                       `json:"status"`
	Body     json.RawMessage           `json:"body"`
	Audit    json.RawMessage           `json:"audit"`
	User     json.RawMessage           `json:"user"`
}

func TestPythonSupportActions(t *testing.T) {
	t.Setenv("OMI_ENV_STAGE", "dev")
	t.Setenv("SUBSCRIPTION_LAUNCH_DATE", "2025-01-01")
	t.Setenv("SUPPORT_TRANSCRIPTION_CREDIT_ENABLED", "true")
	data, err := os.ReadFile("../../parity/port_goldens/support_actions.json.gz")
	if err != nil {
		t.Fatal(err)
	}
	var cases []actionCase
	reader, err := gzip.NewReader(bytes.NewReader(data))
	if err != nil {
		t.Fatal(err)
	}
	decoder := json.NewDecoder(reader)
	decoder.UseNumber()
	if err = decoder.Decode(&cases); err != nil || len(cases) != 216 {
		t.Fatalf("cases %d: %v", len(cases), err)
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var req struct {
			Email []string `json:"email"`
		}
		if json.NewDecoder(r.Body).Decode(&req) != nil || len(req.Email) != 1 {
			t.Error("bad lookup")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		uid := "target"
		switch req.Email[0] {
		case "down@example.org":
			w.WriteHeader(http.StatusServiceUnavailable)
			return
		case "none@example.org":
			uid = ""
		case "other@example.org":
			uid = "other"
		}
		var users []map[string]string
		if uid != "" {
			users = append(users, map[string]string{"localId": uid})
		}
		if writeErr := json.NewEncoder(w).Encode(map[string]any{"users": users}); writeErr != nil {
			t.Error(writeErr)
		}
	}))
	defer srv.Close()
	directory, err := supportadminstore.NewEmailDirectory(t.Context(), "demo-actions", srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	for i, c := range cases {
		t.Run(fmt.Sprintf("%02d", i), func(t *testing.T) {
			b := docstoretest.Open(t)
			seedAction(t, b, c.Seed)
			seedReleased(t, b, c.Released)
			seedParked(t, b, c.Parked)
			w := issueAction(t, b, directory, c)
			if w.Code != c.Status || w.Header().Get("Content-Type") != "application/json" {
				t.Errorf("status %d want %d", w.Code, c.Status)
			}
			audit, id := readAudit(t, b)
			body := w.Body.Bytes()
			if id != "" {
				body = bytes.ReplaceAll(body, []byte(id), []byte("ACTION"))
			}
			compareAction(t, body, c.Body)

			user, err := b.Raw.Doc("users/target").Get(t.Context())
			if err != nil && status.Code(err) != codes.NotFound {
				t.Fatal(err)
			}
			fields := user.Data()
			checkRelease(t, b, c, audit, fields, id)
			compareAction(t, audit, c.Audit)
			compareAction(t, fields, c.User)
			other, err := b.Raw.Doc("users/other").Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			compareAction(t, other.Data(), []byte(`{"keep":true}`))
		})
	}
}

func seedAction(t *testing.T, b docstoretest.Bench, seed map[string]map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc("users/other").Set(t.Context(), map[string]any{"keep": true}); err != nil {
		t.Fatal(err)
	}
	for suffix, f := range seed {
		path := "users/target" + suffix
		if strings.HasPrefix(suffix, "legal_hold_deletion_gates/") || strings.HasPrefix(suffix, "legal_holds/") || strings.HasPrefix(suffix, "account_deletions/") {
			path = suffix
		}
		if _, err := b.Raw.Doc(path).Set(t.Context(), firestoreValue(t, f)); err != nil {
			t.Fatal(err)
		}
	}
}

func firestoreValue(t *testing.T, v any) any {
	t.Helper()
	switch n := v.(type) {
	case map[string]any:
		for k, val := range n {
			n[k] = firestoreValue(t, val)
		}
	case []any:
		for i, val := range n {
			n[i] = firestoreValue(t, val)
		}
	case json.Number:
		if i, err := n.Int64(); err == nil {
			return i
		}
		value, err := n.Float64()
		if err != nil {
			t.Fatal(err)
		}
		return value
	case string:
		if b64, ok := strings.CutPrefix(n, "b64:"); ok {
			data, err := base64.StdEncoding.DecodeString(b64)
			if err != nil {
				t.Fatal(err)
			}
			return data
		}
		if strings.HasPrefix(n, "@") {
			stamp, err := time.Parse(time.RFC3339Nano, n[1:])
			if err != nil {
				t.Fatal(err)
			}
			return stamp
		}
	}
	return v
}

func issueAction(t *testing.T, b docstoretest.Bench, d supportadminstore.EmailDirectory, c actionCase) *httptest.ResponseRecorder {
	t.Helper()
	caller := ops.SupportCaller{Audience: "test", Callers: []string{"fixture@example.org"}, Validate: func(_ context.Context, token, aud string) (*idtoken.Payload, error) {
		if token != "fixture" || aud != "test" {
			return nil, errors.New("unknown test token")
		}
		return &idtoken.Payload{Audience: aud, Issuer: "accounts.google.com", Claims: map[string]any{"email": "FIXTURE@example.org", "email_verified": true}}, nil
	}}
	srv, err := supportServer(b.Store, d, caller, clock.Fixed{T: time.Date(2026, 1, 2, 0, 0, 0, 0, time.UTC)}, testRetention(t, b, c.Path))
	if err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequestWithContext(t.Context(), c.Method, "/v1/support/"+c.Path, bytes.NewReader(c.Input))
	r.Header.Set("Authorization", "bEaReR fixture")
	r.Header.Set("Content-Type", "application/json")
	for _, h := range []string{"Ticket", "Actor", "Reason", "Agent"} {
		r.Header.Set("X-Support-"+h, "example")
	}
	w := httptest.NewRecorder()
	srv.Handler().ServeHTTP(w, r)
	return w
}

func readAudit(t *testing.T, b docstoretest.Bench) (map[string]any, string) {
	t.Helper()
	docs, err := b.Raw.Collection("support_actions").Documents(t.Context()).GetAll()
	if err != nil || len(docs) > 1 {
		t.Fatalf("actions %d %v", len(docs), err)
	}
	if len(docs) == 0 {
		return nil, ""
	}
	id := docs[0].Ref.ID
	if !regexp.MustCompile(`^20260102T000000Z-[a-f0-9]{12}$`).MatchString(id) {
		t.Fatalf("id %q", id)
	}
	return docs[0].Data(), id
}

func compareAction(t *testing.T, value any, want []byte) {
	t.Helper()
	raw, ok := value.([]byte)
	if !ok {
		data, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		raw = data
	}
	canon := func(data []byte) string {
		var v any
		dec := json.NewDecoder(bytes.NewReader(data))
		dec.UseNumber()
		if err := dec.Decode(&v); err != nil {
			t.Fatal(err)
		}
		out, err := json.Marshal(v)
		if err != nil {
			t.Fatal(err)
		}
		return string(out)
	}
	if a, b := canon(raw), canon(want); a != b {
		t.Errorf("got %.700s want %.700s", a, b)
	}
}

func TestRefuseRevokeDuringDeletion(t *testing.T) {
	for _, marker := range []string{"pending_deletion", "running", "wiping"} {
		t.Run(marker, func(t *testing.T) {
			b := docstoretest.Open(t)
			b.Mark(t, "target", map[string]any{"wipe_status": marker})
			seedAction(t, b, map[string]map[string]any{"": {"support_transcription_credit": map[string]any{"g": map[string]any{"seconds": 50}}}})
			w := issueAction(t, b, supportadminstore.EmailDirectory{}, actionCase{Method: "POST", Path: "credits/target/revoke", Input: json.RawMessage(`{"grant_id":"g","apply":true,"approval_id":"ok"}`)})
			if w.Code != http.StatusConflict {
				t.Fatal(w.Code)
			}
			audit, _ := readAudit(t, b)
			if audit["outcome"] != "failed" {
				t.Error("missing refusal audit")
			}
			snap, err := b.Raw.Doc("users/target").Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			compareAction(t, snap.Data(), []byte(`{"support_transcription_credit":{"g":{"seconds":50}}}`))
		})
	}
}

func seedReleased(t *testing.T, b docstoretest.Bench, n int) {
	t.Helper()
	if n == 0 {
		return
	}
	bulk := b.Raw.BulkWriter(t.Context())
	defer bulk.End()
	for i := range n {
		if _, err := bulk.Set(b.Raw.Doc(fmt.Sprintf("legal_holds/a%04d", i)), map[string]any{"active": false}); err != nil {
			t.Fatal(err)
		}
	}
}

func seedParked(t *testing.T, b docstoretest.Bench, n int) {
	t.Helper()
	for i := range n {
		id := fmt.Sprintf("seg%04d", i)
		if _, err := b.Raw.Doc("batch_pipeline_dev_jobs/"+id).Set(t.Context(), map[string]any{
			"state": "allowance_held", "capture_at": float64(i), "segment_id": id, "duration_seconds": 1.5,
			"owner_id": "target", "owner_key": fmt.Sprintf("%x", sha256.Sum256([]byte("target"))),
		}); err != nil {
			t.Fatal(err)
		}
	}
}

func checkRelease(t *testing.T, b docstoretest.Bench, c actionCase, audit, user map[string]any, id string) {
	t.Helper()
	rows, err := b.Raw.Collection("go_paid_releases").Documents(t.Context()).GetAll()
	if err != nil {
		t.Fatal(err)
	}
	if string(c.Release) == "null" {
		if len(rows) != 0 {
			t.Fatal("unexpected release")
		}
		return
	}
	if len(rows) != 1 {
		t.Fatalf("got %d releases", len(rows))
	}
	release := rows[0].Data()
	if !regexp.MustCompile(`^cover-release:[0-9a-f]{32}$`).MatchString(rows[0].Ref.ID) || release["key"] != rows[0].Ref.ID {
		t.Fatal("invalid release key")
	}
	release["key"] = "cover-release:ID"
	compareAction(t, release, c.Release)
	credits, ok := user["support_transcription_credit"].(map[string]any)
	if !ok || credits[id] == nil || audit["after_digest"] != adminopstail.Digest(credits) {
		t.Fatal("grant, action and digest disagree")
	}
	credits["ACTION"] = credits[id]
	delete(credits, id)
	audit["after_digest"] = adminopstail.Digest(credits)
}

func TestSupportServerBoundary(t *testing.T) {
	b := docstoretest.Open(t)
	caller := ops.SupportCaller{Audience: "test", Callers: []string{"fixture@example.org"}, Validate: func(_ context.Context, _, _ string) (*idtoken.Payload, error) {
		return nil, errors.New("unexpected token")
	}}
	server, err := supportServer(b.Store, supportadminstore.EmailDirectory{}, caller, clock.System{}, ops.Retention{})
	if err != nil {
		t.Fatal(err)
	}
	count := 0
	for _, route := range adminopstail.Declaration().Routes {
		if !strings.HasPrefix(route.Pattern, "/v1/support/") {
			continue
		}
		count++
		path := strings.NewReplacer("{uid}", "target", "{conversation_id}", "c").Replace(route.Pattern)
		want := http.StatusUnauthorized
		switch path {
		case "/v1/support/health":
			want = http.StatusOK
		case "/v1/support/holds/target", "/v1/support/holds/target/place", "/v1/support/holds/target/release", "/v1/support/conversation/target/c", "/v1/support/held-uploads/target/cancel", "/v1/support/dsar/target/export":
			want = http.StatusNotFound
		}
		w := httptest.NewRecorder()
		server.Handler().ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), route.Method, path, http.NoBody))
		if w.Code != want {
			t.Errorf("%s: got %d want %d", path, w.Code, want)
		}
	}
	if count != 16 {
		t.Fatal(count)
	}
	if _, id := readAudit(t, b); id != "" {
		t.Fatal("unauthenticated request wrote audit")
	}
}
