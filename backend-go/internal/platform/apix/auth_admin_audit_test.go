package apix_test

import (
	"context"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// testKeyFingerprint is the first 8 hex characters of sha256(testAdminKey).
const testKeyFingerprint = "48baf243"

// auditCapture keeps every record an AdminKey writes, with its attributes flattened.
type auditCapture struct {
	mu      sync.Mutex
	records []capturedRecord
}

type capturedRecord struct {
	level   slog.Level
	message string
	attrs   map[string]string
}

func (c *auditCapture) Enabled(context.Context, slog.Level) bool { return true }

func (c *auditCapture) Handle(_ context.Context, r slog.Record) error {
	rec := capturedRecord{level: r.Level, message: r.Message, attrs: map[string]string{}}
	r.Attrs(func(a slog.Attr) bool {
		rec.attrs[a.Key] = a.Value.String()
		return true
	})
	c.mu.Lock()
	defer c.mu.Unlock()
	c.records = append(c.records, rec)
	return nil
}

func (c *auditCapture) WithAttrs([]slog.Attr) slog.Handler { return c }
func (c *auditCapture) WithGroup(string) slog.Handler      { return c }

func (c *auditCapture) all() []capturedRecord {
	c.mu.Lock()
	defer c.mu.Unlock()
	return append([]capturedRecord(nil), c.records...)
}

func auditedAdmin(t *testing.T, impersonation bool) (*apix.AdminKey, *auditCapture) {
	t.Helper()
	admin, err := apix.NewAdminKey(testAdminKey, impersonation)
	if err != nil {
		t.Fatal(err)
	}
	capture := &auditCapture{}
	return admin.WithAuditLogger(slog.New(capture)), capture
}

func auditBench(t *testing.T, admin *apix.AdminKey) *bench {
	t.Helper()
	return newBench(t,
		unitOf(
			route("GET", "/v1/things/{id}", userPolicy(), echo),
			route("POST", "/v1/admin/things", adminPolicy(), echo),
		),
		withAuth(apix.AuthAdminKeyUID, admin), withAuth(apix.AuthAdminKey, admin))
}

// assertNoSecret fails when the key, or any token carrying it, reaches a record.
func assertNoSecret(t *testing.T, records []capturedRecord) {
	t.Helper()
	for _, rec := range records {
		if strings.Contains(rec.message, testAdminKey) {
			t.Fatalf("record message carries the admin key: %q", rec.message)
		}
		for key, value := range rec.attrs {
			if strings.Contains(value, testAdminKey) || strings.Contains(value, "Bearer") {
				t.Fatalf("attribute %s carries a credential: %q", key, value)
			}
		}
	}
}

func onlyRecord(t *testing.T, capture *auditCapture) capturedRecord {
	t.Helper()
	records := capture.all()
	if len(records) != 1 {
		t.Fatalf("want one audit record, got %d: %+v", len(records), records)
	}
	assertNoSecret(t, records)
	return records[0]
}

func TestAdminImpersonationWritesAttributedAuditRecord(t *testing.T) {
	t.Parallel()
	admin, capture := auditedAdmin(t, true)
	b := auditBench(t, admin)
	got := b.do(t, request{method: "GET", path: "/v1/things/7?token=" + testAdminKey + "&q=1", uid: testUID, headers: map[string]string{
		"X-Forwarded-For": " 203.0.113.9 , 10.0.0.1",
		"User-Agent":      "omi-tool/1.0\r\ninjected: yes",
		"X-Admin-User":    "ops@example.com",
	}})
	if got.Code != http.StatusOK {
		t.Fatalf("status %d %s", got.Code, got.Body)
	}
	rec := onlyRecord(t, capture)
	if rec.level != slog.LevelWarn || rec.message != "ADMIN_KEY auth used to impersonate" {
		t.Fatalf("record %v %q", rec.level, rec.message)
	}
	want := map[string]string{
		"event":            "admin_key_impersonation",
		"auth_surface":     "go_apid",
		"impersonated_uid": testUID,
		"method":           "GET",
		"path":             "/v1/things/7",
		"client_ip":        "192.0.2.1",
		"remote_addr":      "192.0.2.1",
		"forwarded_for":    "203.0.113.9 , 10.0.0.1",
		"user_agent":       "omi-tool/1.0injected: yes",
		"key_fingerprint":  testKeyFingerprint,
		"x_admin_user":     "ops@example.com",
	}
	for key, value := range want {
		if rec.attrs[key] != value {
			t.Errorf("%s = %q, want %q", key, rec.attrs[key], value)
		}
	}
}

func TestAdminImpersonationAuditFallsBackToRemoteAddrAndTruncates(t *testing.T) {
	t.Parallel()
	admin, capture := auditedAdmin(t, true)
	long := strings.Repeat("a", 300)
	in := apix.Input{
		Header: func(name string) string {
			switch name {
			case "Authorization":
				return "Bearer " + testAdminKey + testUID
			case "User-Agent":
				return long
			case "X-Admin-User":
				return long
			}
			return ""
		},
		RemoteAddr: "198.51.100.4:51234",
	}
	if _, refused := admin.Authenticate(t.Context(), apix.AuthAdminKeyUID, in); refused != nil {
		t.Fatalf("refused: %+v", refused)
	}
	rec := onlyRecord(t, capture)
	if rec.attrs["client_ip"] != "198.51.100.4" || rec.attrs["remote_addr"] != "198.51.100.4" {
		t.Errorf("client_ip = %q remote_addr = %q", rec.attrs["client_ip"], rec.attrs["remote_addr"])
	}
	if _, present := rec.attrs["forwarded_for"]; present {
		t.Error("forwarded_for logged without the header")
	}
	if len(rec.attrs["user_agent"]) != 128 || len(rec.attrs["x_admin_user"]) != 128 {
		t.Errorf("user_agent %d bytes, x_admin_user %d bytes", len(rec.attrs["user_agent"]), len(rec.attrs["x_admin_user"]))
	}
	if rec.attrs["method"] != "unknown" || rec.attrs["path"] != "unknown" {
		t.Errorf("method %q path %q", rec.attrs["method"], rec.attrs["path"])
	}
}

// A long uid authenticates whole; only its copy in the audit record is capped.
func TestAdminImpersonationAuditCapsLoggedUID(t *testing.T) {
	t.Parallel()
	admin, capture := auditedAdmin(t, true)
	uid := strings.Repeat("u", 300)
	in := apix.Input{Header: func(name string) string {
		if name == "Authorization" {
			return "Bearer " + testAdminKey + uid
		}
		return ""
	}}
	p, refused := admin.Authenticate(t.Context(), apix.AuthAdminKeyUID, in)
	if refused != nil {
		t.Fatalf("refused: %+v", refused)
	}
	if p.Class != apix.AuthAdminKeyUID || p.Tenant != uid {
		t.Fatalf("principal %v tenant %d bytes, want the full 300-byte uid", p.Class, len(p.Tenant))
	}
	rec := onlyRecord(t, capture)
	if logged := rec.attrs["impersonated_uid"]; logged != uid[:128] {
		t.Errorf("impersonated_uid %d bytes, want the first 128", len(logged))
	}
}

// A spoofed X-Forwarded-For entry never becomes client_ip: with one trusted proxy hop the
// client address is the entry that proxy appended, and the whole header stays apart.
func TestAdminAuditClientIPTrustsOnlyConfiguredProxyHops(t *testing.T) {
	t.Parallel()
	admin, capture := auditedAdmin(t, true)
	b := newBench(t, unitOf(route("GET", "/v1/things/{id}", userPolicy(), echo)),
		withAuth(apix.AuthAdminKeyUID, admin), withConfig(func(c *apix.Config) { c.TrustedProxyHops = 1 }))
	long := strings.Repeat("9", 300)
	got := b.do(t, request{method: "GET", path: "/v1/things/7", uid: testUID, headers: map[string]string{
		"X-Forwarded-For": "198.51.100.66, " + long + ", 203.0.113.9",
	}})
	if got.Code != http.StatusOK {
		t.Fatalf("status %d %s", got.Code, got.Body)
	}
	rec := onlyRecord(t, capture)
	if rec.attrs["client_ip"] != "203.0.113.9" || rec.attrs["remote_addr"] != "192.0.2.1" {
		t.Errorf("client_ip = %q remote_addr = %q", rec.attrs["client_ip"], rec.attrs["remote_addr"])
	}
	if forwarded := rec.attrs["forwarded_for"]; len(forwarded) != 256 || !strings.HasPrefix(forwarded, "198.51.100.66, 999") {
		t.Errorf("forwarded_for %d bytes: %q", len(forwarded), forwarded)
	}
}

func TestAdminHeaderAuthWritesAttributedAuditRecord(t *testing.T) {
	t.Parallel()
	admin, capture := auditedAdmin(t, true)
	b := auditBench(t, admin)
	r := httptest.NewRequestWithContext(t.Context(), "POST", "/v1/admin/things?secret-key="+testAdminKey, strings.NewReader("{}"))
	r.Header.Set("Secret-Key", testAdminKey)
	r.Header.Set("Content-Type", "application/json")
	r.RemoteAddr = "192.0.2.7:4000"
	w := httptest.NewRecorder()
	b.handler.ServeHTTP(w, r)
	if w.Code != http.StatusOK {
		t.Fatalf("status %d %s", w.Code, w.Body)
	}
	rec := onlyRecord(t, capture)
	if rec.message != "ADMIN_KEY header auth used" {
		t.Fatalf("message %q", rec.message)
	}
	want := map[string]string{
		"event": "admin_key_header_auth", "auth_surface": "go_apid", "method": "POST",
		"path": "/v1/admin/things", "client_ip": "192.0.2.7", "remote_addr": "192.0.2.7", "user_agent": "unknown",
		"key_fingerprint": testKeyFingerprint,
	}
	for key, value := range want {
		if rec.attrs[key] != value {
			t.Errorf("%s = %q, want %q", key, rec.attrs[key], value)
		}
	}
	if _, present := rec.attrs["impersonated_uid"]; present {
		t.Error("header auth names an impersonated uid")
	}
}

func TestRefusedAdminKeyWritesNoAuditRecord(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		impersonation bool
		class         apix.AuthClass
		headers       map[string]string
	}{
		"impersonation disabled": {false, apix.AuthAdminKeyUID, map[string]string{"Authorization": "Bearer " + testAdminKey + testUID}},
		"wrong key":              {true, apix.AuthAdminKeyUID, map[string]string{"Authorization": "Bearer x" + testAdminKey[1:] + testUID}},
		"key without uid":        {true, apix.AuthAdminKeyUID, map[string]string{"Authorization": "Bearer " + testAdminKey}},
		"no authorization":       {true, apix.AuthAdminKeyUID, map[string]string{}},
		"wrong header key":       {true, apix.AuthAdminKey, map[string]string{"Secret-Key": "x" + testAdminKey[1:]}},
	}
	for name, tc := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			admin, capture := auditedAdmin(t, tc.impersonation)
			in := apix.Input{Header: func(h string) string { return tc.headers[h] }, Method: "GET", URLPath: "/v1/things/7"}
			if _, refused := admin.Authenticate(t.Context(), tc.class, in); refused == nil {
				t.Fatal("accepted")
			}
			if records := capture.all(); len(records) != 0 {
				t.Fatalf("refused auth wrote %d audit records: %+v", len(records), records)
			}
		})
	}
}
