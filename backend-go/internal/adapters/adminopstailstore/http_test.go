package adminopstailstore_test

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	store "github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	api "github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type gate struct{ db *docstore.Store }

func (g gate) Status(ctx context.Context, uid string) (apix.Marker, error) {
	m, err := g.db.ReadDeletionMarker(ctx, uid)
	return apix.Marker{Exists: m != nil, Status: m["wipe_status"]}, err
}

type example struct {
	name, method, url string
	class             apix.AuthClass
	body, want        string
	status            int
}

func examples() []example {
	return []example{
		{"feedback", "POST", "/v1/admin/feedback/reports/2025-12-30/generate", apix.AuthAdminKey, ``, `2025-12-30`, 200},
		{"yesterday", "POST", "/v1/admin/feedback/reports/generate-yesterday", apix.AuthAdminKey, ``, `2025-12-31`, 200},
		{"bundle", "POST", "/v1/mobile/device-diagnostics", apix.AuthFirebaseUser, `{"bundle_base64":"eyJzY2hlbWFfdmVyc2lvbiI6Mn0="}`, `0123456789AB`, 201},
		{"chunk", "POST", "/v1/mobile/chunk-diagnostics", apix.AuthFirebaseUser, `{"version":1,"window":40908,"observed_ms":1767225600000,"since_ms":1767225599000,"platform":"ios","report_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","page":0,"pages":1,"omitted":0,"health":{},"chunks":[]}`, `accepted`, 201},
		{"report", "GET", "/memory/admin/users/fixture-owner/non-active-route-report?expected_source_ids=a,,b", apix.AuthAdminKey, ``, `["a","b"]`, 200},
		{"lifecycle", "POST", "/memory/admin/users/fixture-owner/short-term-lifecycle/run?run_id=pass", apix.AuthAdminKey, ``, `"evaluated_count":6`, 200},
		{"health", "GET", "/v1/support/health", apix.AuthNone, ``, `omi-support-api`, 200},
		{"resolveAccount", "GET", "/v1/support/account/resolve?email=Test@example.org", apix.AuthSupportCaller, ``, `fixture-owner`, 200},
		{"dossier", "GET", "/v1/support/account/fixture-owner", apix.AuthSupportCaller, ``, `unavailable_sections`, 200},
		{"trace", "GET", "/v1/support/trace/fixture-owner?from=2025-12-30T00:00:00Z&to=2025-12-31T00:00:00Z", apix.AuthSupportCaller, ``, `"truncated":true`, 200},
		{"conversation", "GET", "/v1/support/conversation/fixture-owner/conv1?customer_consent=true", apix.AuthSupportCaller, ``, `consented`, 200},
		{"listHolds", "GET", "/v1/support/holds", apix.AuthSupportCaller, ``, `"holds":[]`, 200},
		{"holdStatus", "GET", "/v1/support/holds/fixture-owner", apix.AuthSupportCaller, ``, `hold status`, 200},
		{"place", "POST", "/v1/support/holds/fixture-owner/place", apix.AuthSupportCaller, `{}`, `hold place`, 200},
		{"release", "POST", "/v1/support/holds/fixture-owner/release", apix.AuthSupportCaller, `{"apply":true,"approval_id":"ok"}`, `hold release`, 200},
		{"retention", "GET", "/v1/support/retention/fixture-owner?month=2025-12", apix.AuthSupportCaller, ``, `2025-12`, 200},
		{"credits", "GET", "/v1/support/credits/fixture-owner?namespace=batch_pipeline_dev", apix.AuthSupportCaller, ``, `held_units`, 200},
		{"grant", "POST", "/v1/support/credits/fixture-owner/grant", apix.AuthSupportCaller, `{"seconds":90,"namespace":"batch_pipeline_dev"}`, `apply_would_refuse`, 200},
		{"revoke", "POST", "/v1/support/credits/fixture-owner/revoke", apix.AuthSupportCaller, `{"grant_id":"g"}`, `would_revoke`, 200},
		{"exportAccount", "POST", "/v1/support/dsar/fixture-owner/export", apix.AuthSupportCaller, `{"approval_note_id":"reviewed"}`, `"days":7`, 200},
		{"uploads", "GET", "/v1/support/held-uploads/fixture-owner", apix.AuthSupportCaller, ``, `"uploads":[]`, 200},
		{"cancel", "POST", "/v1/support/held-uploads/fixture-owner/cancel", apix.AuthSupportCaller, `{"job_ids":["a"]}`, `held-uploads cancel`, 200},
		{"channel", "PUT", "/v1/users/release-channel", apix.AuthFirebaseUser, `{"release_channel":"dev","app_build":7}`, ``, 204},
		{"runs", "GET", "/v1/dream/runs", apix.AuthFirebaseUser, ``, `"limit":10`, 200},
		{"canary", "POST", "/v2/dream-agent/canary", apix.AuthInternalOIDC, ``, `canary`, 200},
		{"dreamSweep", "POST", "/v2/dream-agent/sweep", apix.AuthInternalOIDC, ``, `"complete":2`, 200},
		{"submit", "POST", "/v2/internal/app-review-config/submissions", apix.AuthSignedToken, `{"platform":"ios","version":"1.2.3","submitted_at":"2026-01-01T00:00:00Z"}`, `1.2.3`, 200},
		{"reviewSweep", "POST", "/v2/app-review-config/sweep", apix.AuthInternalOIDC, ``, `review`, 200},
		{"retry", "POST", "/v2/summary-auto-retry/sweep", apix.AuthInternalOIDC, ``, `retry`, 200},
		{"prompts", "GET", "/v2/desktop/prompts", apix.AuthFirebaseUser, ``, `poll-1`, 200},
	}
}

func setup(t *testing.T, b docstoretest.Bench) http.Handler {
	t.Helper()
	return setupCaller(t, b, remote{})
}

func setupCaller(t *testing.T, b docstoretest.Bench, caller apix.Authenticator) http.Handler {
	t.Helper()
	now := clock.Fixed{T: time.UnixMilli(1767225600000)}
	r := remote{}
	u, err := api.Unit(api.Ports{Clock: now, Store: store.Store{DB: b.Store}, Jobs: r, Storage: r, Reports: r, Support: r, Retention: r.Retention, Inspections: r, Customer: store.Store{DB: b.Store}, Balance: store.Store{DB: b.Store}, Commands: r,
		Audit: store.Audit{DB: b.Store, Clock: now}, Diagnostics: r, Config: api.Config{Stage: "dev", DreamEnabled: true, ChunkEnabled: true, ReviewToken: "receipt"}})
	if err != nil {
		t.Fatal(err)
	}
	if len(u.Routes) != len(examples()) {
		t.Fatal("route coverage drift")
	}
	auth := make(apix.Authenticators)
	auth[apix.AuthSupportCaller] = caller
	auth[apix.AuthInternalOIDC] = r
	auth[apix.AuthAdminKey] = store.Admin{Key: "test-key"}
	auth[apix.AuthFirebaseUser] = r
	return apitest.Open(t, u, apitest.Deps{Gate: gate{b.Store}, Limiter: apitest.Unlimited{}, Auth: auth}).Handler()
}

func invoke(t *testing.T, h http.Handler, e example, authenticated bool) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), e.method, e.url, strings.NewReader(e.body))
	r.Header.Set("Content-Type", "application/json")
	if authenticated {
		r.Header.Set("Authorization", e.class.String())
		if e.class == apix.AuthAdminKey {
			header := "X-Admin-Key"
			if strings.HasPrefix(e.url, "/memory/") {
				header = "Secret-Key"
			}
			r.Header.Set(header, "test-key")
		}
		r.Header.Set("X-Review-Config-Token", "receipt")
		r.Header.Set("X-Support-Actor", "operator")
		r.Header.Set("X-Support-Ticket", "request")
		r.Header.Set("X-Support-Reason", "read%20request")
		scope := "tasks"
		r.Header.Set("X-Test-Scope", scope)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	return w
}

func put(t *testing.T, b docstoretest.Bench, path string, data api.Object) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), data); err != nil {
		t.Fatal(err)
	}
}

func TestHTTPRoutes(t *testing.T) {
	b := docstoretest.Open(t)
	h := setup(t, b)
	uid := "owner"
	put(t, b, "users/fixture-owner", api.Object{"support_transcription_credit": api.Object{"g": api.Object{"seconds": 1, "granted_at": 1767225600, "expires_at": 1767484800}}})
	put(t, b, "desktop_prompts/poll-1", api.Object{"active": true, "question": "Ready?", "type": "stars"})
	for _, e := range examples() {
		t.Run(e.name, func(t *testing.T) {
			e.url = strings.ReplaceAll(e.url, "TARGET", uid)
			if e.class != apix.AuthNone {
				w := invoke(t, h, e, false)
				if w.Code != 403 && w.Code != 401 {
					t.Fatalf("unprotected route %d", w.Code)
				}
			}
			w := invoke(t, h, e, true)
			if w.Code != e.status || !strings.Contains(w.Body.String(), e.want) || strings.Contains(w.Body.String(), "private") {
				t.Fatalf("status %d body %s", w.Code, w.Body.String())
			}
		})
	}
	verifyDocuments(t, b)
}

func verifyDocuments(t *testing.T, b docstoretest.Bench) {
	t.Helper()
	for path, fields := range map[string]api.Object{
		"users/fixture-owner": {"dream_release_channel": "dev", "dream_app_build": int64(7)},
	} {
		doc, err := b.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		for key, v := range fields {
			if doc.Data()[key] != v {
				t.Errorf("wrong %s", key)
			}
		}
	}
	audit, err := b.Raw.Collection("support_actions").Documents(t.Context()).GetAll()
	if err != nil || len(audit) != 15 {
		t.Fatalf("audits = %d, %v", len(audit), err)
	}
	for _, doc := range audit {
		if doc.Data()["outcome"] != "succeeded" || doc.Data()["reason"] != "read request" {
			t.Fatal("audit incomplete")
		}
	}
	chunks, err := b.Raw.Collection("users/fixture-owner/mobile_chunk_diagnostics").Documents(t.Context()).GetAll()
	if err != nil || len(chunks) != 1 {
		t.Fatalf("chunks = %d, %v", len(chunks), err)
	}
	expires, ok := chunks[0].Data()["expires_at"].(time.Time)
	if !ok || !expires.Equal(time.UnixMilli(1767225600000).Add(30*24*time.Hour)) {
		t.Fatal("invalid TTL")
	}
}

func TestFences(t *testing.T) {
	b := docstoretest.Open(t)
	h := setup(t, b)
	s := store.Store{DB: b.Store}
	uid := "fixture-owner"
	user := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: uid}})
	if err := s.Check(t.Context(), user, "different", false); err == nil {
		t.Fatal("cross-owner access")
	}
	put(t, b, "legal_holds/"+uid, api.Object{"active": true, "schema_version": "legal_hold.v1", "issuer": "admin"})
	for _, i := range []int{2, 3, 5, 21, 22} {
		e := examples()[i]
		e.url = strings.ReplaceAll(e.url, "TARGET", uid)
		if i == 21 {
			e.body = `{"job_ids":["one"],"apply":true,"approval_id":"reviewed"}`
		}
		if w := invoke(t, h, e, true); w.Code != 409 {
			t.Errorf("%s hold %d %s", e.name, w.Code, w.Body.String())
		}
	}
	put(t, b, "legal_holds/"+uid, api.Object{"active": false})
	if w := invoke(t, h, examples()[22], true); w.Code != 503 {
		t.Error("malformed hold accepted")
	}
	put(t, b, "legal_holds/"+uid, api.Object{"active": false, "schema_version": "legal_hold.v1", "issuer": "admin"})
	b.Mark(t, uid, api.Object{"wipe_status": "pending"})
	if err := s.Channel(t.Context(), user, "dev", nil); err == nil {
		t.Fatal("marker bypass")
	}
	for _, i := range []int{4, 8, 22} {
		e := examples()[i]
		e.url = strings.ReplaceAll(e.url, "TARGET", uid)
		want := 409
		if i == 22 {
			want = 403
		}
		if w := invoke(t, h, e, true); w.Code != want {
			t.Errorf("%s marker %d", e.name, w.Code)
		}
	}
	if b.Exists(t, "users/"+uid) {
		t.Fatal("fenced data persisted")
	}
}

func TestHTTPRefusals(t *testing.T) {
	b := docstoretest.Open(t)
	h := setup(t, b)
	for _, tt := range []struct {
		index  int
		body   string
		status int
	}{
		{3, `{"private":"sensitive"}`, 422}, {14, `{"apply":true}`, 422}, {17, `{"seconds":1,"hours":1}`, 422},
		{19, `{}`, 422}, {21, `{"all_legacy":true}`, 422}, {22, `{"release_channel":"dev","app_build":-1}`, 422},
		{26, `{"platform":"ios","version":"1.0.1","submitted_at":"2020-01-01T00:00:00Z"}`, 409},
	} {
		e := examples()[tt.index]
		e.body = tt.body
		w := invoke(t, h, e, true)
		if w.Code != tt.status || strings.Contains(w.Body.String(), "sensitive") {
			t.Errorf("%s: %d %s", e.name, w.Code, w.Body.String())
		}
	}
	for _, header := range []string{"Secret-Key", "X-Admin-Key"} {
		r := httptest.NewRequestWithContext(t.Context(), "POST", "/v1/admin/feedback/reports/generate-yesterday", nil)
		key := "test-key"
		if header == "X-Admin-Key" {
			key = "wrong"
		}
		r.Header.Set(header, key)
		w := httptest.NewRecorder()
		h.ServeHTTP(w, r)
		if w.Code != 403 {
			t.Errorf("wrong key accepted: %d", w.Code)
		}
	}
	records, err := b.Raw.Collection("support_actions").Documents(t.Context()).GetAll()
	if err != nil || len(records) != 0 {
		t.Fatal("validation reached audit", err)
	}
}
