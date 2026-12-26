package supportadminstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	api "github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type cliVerifier struct{ FirebaseTokens }

func (cliVerifier) VerifySupportToken(_ context.Context, token string) (string, error) {
	if token == "invalid" {
		return "", errors.New("unverified fixture")
	}
	return token, nil
}

func TestPythonSupportCLI(t *testing.T) {
	var cases []struct {
		Headers  map[string]string `json:"headers"`
		UID      string            `json:"uid"`
		Role     string            `json:"role"`
		Expiry   any               `json:"expiry"`
		Expected struct {
			Status int               `json:"status"`
			Body   map[string]string `json:"body"`
		} `json:"expected"`
	}
	data, err := os.ReadFile("../../../parity/port_goldens/support_cli.json")
	if err != nil {
		t.Fatal(err)
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) != 9 {
		t.Fatalf("CLI cases %d: %v", len(cases), err)
	}
	b := docstoretest.Open(t)
	handler := supportHandler(t, b, EmailDirectory{})
	for i, c := range cases {
		if c.Role != "" {
			doc := map[string]any{"role": c.Role}
			if year, ok := c.Expiry.(float64); ok {
				c.Expiry = time.Date(int(year), 1, 1, 0, 0, 0, 0, time.UTC)
			}
			if c.Expiry != nil {
				doc["expires_at"] = c.Expiry
			}
			if _, err = b.Raw.Doc("supportData/"+c.UID).Set(t.Context(), doc); err != nil {
				t.Fatal(err)
			}
		}
		for _, path := range []string{"/v1/support/lookup", "/v1/support/trace"} {
			r := httptest.NewRequestWithContext(t.Context(), "GET", path, nil)
			for k, v := range c.Headers {
				r.Header.Set(k, v)
			}
			w := httptest.NewRecorder()
			handler.ServeHTTP(w, r)
			var body map[string]string
			if w.Code != c.Expected.Status || w.Header().Get("Content-Type") != "application/json" || json.Unmarshal(w.Body.Bytes(), &body) != nil || !maps.Equal(body, c.Expected.Body) {
				t.Fatalf("case %d %s: got %d %s %s, want %v", i, path, w.Code, w.Header().Get("Content-Type"), w.Body, c.Expected)
			}
		}
	}
	for _, collection := range []string{"support_actions", "support_audit_log"} {
		if rows, err := b.Raw.Collection(collection).Documents(t.Context()).GetAll(); err != nil || len(rows) != 0 {
			t.Fatalf("unexpected audits %d: %v", len(rows), err)
		}
	}
}

func supportHandler(t *testing.T, b docstoretest.Bench, d EmailDirectory) http.Handler {
	t.Helper()
	roles, err := New(b.Store, nil)
	if err != nil {
		t.Fatal(err)
	}
	now := clock.Fixed{T: time.Date(2026, 1, 2, 0, 0, 0, 0, time.UTC)}
	auth := make(apix.Authenticators)
	auth[apix.AuthFirebaseUser] = SupportAuth{Verify: cliVerifier{}.VerifySupportToken, Roles: roles, Clock: now}
	return apitest.Open(t, api.SupportUnit(SupportPorts(b.Store, d, now)), apitest.Deps{Auth: auth, Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, Clock: now}).Handler()
}

func TestPythonSupportReads(t *testing.T) {
	data, err := os.ReadFile("../../../parity/port_goldens/support_reads.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Path   string                    `json:"path"`
		Seed   map[string]map[string]any `json:"seed"`
		Status int                       `json:"status"`
		Body   json.RawMessage           `json:"body"`
		Audit  json.RawMessage           `json:"audit"`
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) != 58 {
		t.Fatalf("reads %d: %v", len(cases), err)
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var req struct {
			Email []string `json:"email"`
		}
		if r.Method != http.MethodPost || r.URL.Path != "/identitytoolkit.googleapis.com/v1/projects/demo-cli/accounts:lookup" || json.NewDecoder(r.Body).Decode(&req) != nil || len(req.Email) != 1 {
			t.Errorf("unexpected lookup %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		switch req.Email[0] {
		case "none@example.org":
			if _, writeErr := fmt.Fprint(w, "{}"); writeErr != nil {
				t.Error(writeErr)
			}
		case "down@example.org":
			w.WriteHeader(http.StatusServiceUnavailable)
		case "other@example.org":
			if _, writeErr := fmt.Fprint(w, `{"users":[{"localId":"other"}]}`); writeErr != nil {
				t.Error(writeErr)
			}
		default:
			if _, writeErr := fmt.Fprint(w, `{"users":[{"localId":"target"}]}`); writeErr != nil {
				t.Error(writeErr)
			}
		}
	}))
	defer srv.Close()
	d, err := NewEmailDirectory(t.Context(), "demo-cli", srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Run("deletion", func(t *testing.T) {
		b := docstoretest.Open(t)
		put(t, b, "supportData/reader", map[string]any{"role": "support:read"})
		b.Mark(t, "target", map[string]any{"wipe_status": "wiping"})
		for _, path := range []string{"lookup?email=fixture@example.org", "trace?email=fixture@example.org&from=2026-01-01T00:00:00Z&to=2026-01-02T00:00:00Z"} {
			r := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/support/"+path, nil)
			r.Header.Set("Authorization", "Bearer reader")
			w := httptest.NewRecorder()
			supportHandler(t, b, d).ServeHTTP(w, r)
			if w.Code != http.StatusServiceUnavailable {
				t.Errorf("deletion response %d", w.Code)
			}
		}
		checkCLIAudit(t, b, []byte("null"))
	})
	for i, c := range cases {
		t.Run(fmt.Sprintf("%02d", i), func(t *testing.T) {
			b := docstoretest.Open(t)
			put(t, b, "supportData/reader", map[string]any{"role": "support:read"})
			put(t, b, "users/other", map[string]any{"last_active_platform": "desktop"})
			updates := map[string]time.Time{}
			for suffix, fields := range c.Seed {
				for k, v := range fields {
					if str, ok := v.(string); ok && strings.HasPrefix(str, "@") {
						stamp, err := time.Parse(time.RFC3339Nano, str[1:])
						if err != nil {
							t.Fatal(err)
						}
						fields[k] = stamp
					}
				}
				path := "users/target" + suffix
				res, err := b.Raw.Doc(path).Set(t.Context(), fields)
				if err != nil {
					t.Fatal(err)
				}
				updates[path] = res.UpdateTime
			}
			r := httptest.NewRequestWithContext(t.Context(), "GET", "/v1/support/"+c.Path, nil)
			r.Header.Set("Authorization", "Bearer reader")
			w := httptest.NewRecorder()
			supportHandler(t, b, d).ServeHTTP(w, r)
			if w.Code != c.Status || w.Header().Get("Content-Type") != "application/json" {
				t.Errorf("got %d %.300s want %d", w.Code, w.Body.String(), c.Status)
			}
			compareCLI(t, w.Body.Bytes(), c.Body)
			for path, stamp := range updates {
				snap, err := b.Raw.Doc(path).Get(t.Context())
				if err != nil || !stamp.Equal(snap.UpdateTime) {
					t.Errorf("changed %s: %v", path, err)
				}
			}
			checkCLIAudit(t, b, c.Audit)
		})
	}
}
func compareCLI(t *testing.T, got, want []byte) {
	t.Helper()
	canonical := func(data []byte) string {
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
	if a, b := canonical(got), canonical(want); a != b {
		t.Errorf("got %.500s want %.500s", a, b)
	}
}
func checkCLIAudit(t *testing.T, b docstoretest.Bench, want []byte) {
	t.Helper()
	if rows, err := b.Raw.Collection("support_actions").Documents(t.Context()).GetAll(); err != nil || len(rows) != 0 {
		t.Fatalf("actions %d: %v", len(rows), err)
	}
	rows, err := b.Raw.Collection("support_audit_log").Documents(t.Context()).GetAll()
	if err != nil || len(rows) > 1 {
		t.Fatalf("audits %d: %v", len(rows), err)
	}
	var audit map[string]any
	if len(rows) == 1 {
		fields := rows[0].Data()
		if _, ok := fields["at"].(time.Time); !ok {
			t.Fatal("missing timestamp")
		}
		delete(fields, "at")
		audit = map[string]any{}
		for k, v := range fields {
			if stamp, ok := v.(time.Time); ok {
				audit[k] = map[string]string{"timestampValue": stamp.UTC().Format(time.RFC3339Nano)}
			} else {
				audit[k] = map[string]any{"stringValue": v}
			}
		}
	}
	data, err := json.Marshal(audit)
	if err != nil {
		t.Fatal(err)
	}
	compareCLI(t, data, want)
}
