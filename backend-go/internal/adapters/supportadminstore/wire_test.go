package supportadminstore_test

import (
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestFastAPIValidationBeforeAccess(t *testing.T) {
	t.Parallel()
	p := &backends{owner: owner, role: true}
	h, _ := staged(t, p, testKey, apitest.Unlimited{})
	const chunk = "/v1/admin/chunk-diagnostics/lookup"
	for _, tc := range []struct {
		path, body string
		headers    map[string]string
		want       []string
	}{
		{"/v1/admin/fair-use/flagged", "", nil, []string{"header/X-Admin-Key:missing"}},
		{"/v1/admin/fair-use/flagged", "", map[string]string{"Secret-Key": testKey}, []string{"header/X-Admin-Key:missing"}},
		{"/v1/support/trace", "", supportHeaders(), []string{"query/email:missing", "query/from:missing", "query/to:missing"}},
		{"/v1/support/lookup", "", supportHeaders(), []string{"query/email:missing"}},
		{"/v1/admin/feedback/reports?limit=91", "", adminHeaders(), []string{"query/limit:less_than_equal"}},
		{"/v1/admin/feedback/reports?limit=0", "", adminHeaders(), []string{"query/limit:greater_than_equal"}},
		{chunk, `{"uid":"test","window":1,"z":1,"a":2}`, adminHeaders(), []string{"body/z:extra_forbidden", "body/a:extra_forbidden"}},
		{chunk, "{}", adminHeaders(), []string{"body/uid:missing", "body/window:missing"}},
		{chunk, `{"UID":"test","window":null}`, adminHeaders(), []string{"body/uid:missing", "body/window:int_type", "body/UID:extra_forbidden"}},
		{chunk, `{"uid":null,"window":"1","after":42}`, adminHeaders(), []string{"body/uid:string_type", "body/window:int_type", "body/after:string_type"}},
		{chunk, `{"uid":"target","window":2147483648,"after":"ABC"}`, adminHeaders(), []string{"body/window:less_than_equal", "body/after:string_pattern_mismatch"}},
	} {
		method := "GET"
		if tc.path == chunk {
			method = "POST"
		}
		res := send(t, h, method, tc.path, tc.body, tc.headers)
		var response struct {
			Detail []struct {
				Loc  []string `json:"loc"`
				Type string   `json:"type"`
			} `json:"detail"`
		}
		if err := json.Unmarshal(res.Body.Bytes(), &response); err != nil || res.Code != 422 || len(p.steps) != 0 {
			t.Fatalf("%s: %d %s steps %v", tc.path, res.Code, res.Body, p.steps)
		}
		var got []string
		for _, part := range response.Detail {
			got = append(got, strings.Join(part.Loc, "/")+":"+part.Type)
		}
		if !slices.Equal(got, tc.want) {
			t.Errorf("%s got %v want %v", tc.path, got, tc.want)
		}
	}
}

func TestAmbiguousCredentialsRefused(t *testing.T) {
	t.Parallel()
	p := &backends{owner: owner, role: true}
	h, _ := staged(t, p, testKey, apitest.Unlimited{})
	for _, name := range []string{"X-Admin-Key", "X-Admin-User", "X-Admin-Assertion", "Authorization"} {
		path, headers, want := "/v1/admin/fair-use/user/"+owner, adminHeaders(), 403
		if name == "Authorization" {
			path, headers, want = "/v1/support/lookup?email=a%40b.test", supportHeaders(), 401
		}
		req := httptest.NewRequestWithContext(t.Context(), "GET", path, nil)
		for k, v := range headers {
			req.Header.Set(k, v)
		}
		req.Header.Add(name, "second")
		res := httptest.NewRecorder()
		h.ServeHTTP(res, req)
		if res.Code != want || len(p.steps) != 0 {
			t.Fatalf("%s status %d steps %v", name, res.Code, p.steps)
		}
	}
}

func TestEveryRouteHasWriteEffects(t *testing.T) {
	t.Parallel()
	p := &backends{owner: owner, role: true}
	h, unit := staged(t, p, testKey, apitest.Unlimited{})
	for _, r := range unit.Routes {
		p.steps = nil
		path := strings.NewReplacer("{case_ref}", caseRef, "{uid}", owner, "{event_id}", "event", "{report_date}", "2026-12-10", "{ticket}", ticket).Replace(r.Pattern)
		headers := adminHeaders()
		switch r.Policy.Auth[0] {
		case apix.AuthFirebaseUser:
			if !strings.HasPrefix(path, "/v1/support/") {
				headers = map[string]string{"Authorization": apitest.Bearer(owner)}
				break
			}
			headers = supportHeaders()
			path += "?email=a%40b.test&from=2026-12-01T00:00:00Z&to=2026-12-02T00:00:00Z"
		case apix.AuthSupportCaller:
			t.Fatal("unexpected service caller")
		case apix.AuthNone:
			headers = nil
		case apix.AuthAdminKey:
		case apix.AuthAdminKeyUID, apix.AuthDevAPIKey, apix.AuthMCPKey, apix.AuthMCPOAuth, apix.AuthInternalOIDC, apix.AuthSignedToken:
			fallthrough
		default:
			t.Fatalf("unexpected auth %v", r.Policy.Auth)
		}
		body := ""
		if r.Method == http.MethodPost {
			body = `{"uid":"target-test","window":0}`
		}
		res := send(t, h, r.Method, path, body, headers)
		first, last := "audit started", "audit finished"
		if strings.HasPrefix(path, "/v1/support/") {
			first, last = "legacy audit", "legacy audit"
		}
		if strings.HasPrefix(path, "/v1/fair-use/") {
			first, last = "fenced expiry", "invalidate cache"
		}
		if res.Code != 200 || !slices.Contains(p.steps, first) || p.steps[len(p.steps)-1] != last {
			t.Errorf("%s %d %v", path, res.Code, p.steps)
		}
	}
}

func TestMountReadOnlyRejectsAllSupportRoutes(t *testing.T) {
	t.Parallel()
	_, unit := staged(t, &backends{}, testKey, apitest.Unlimited{})
	if len(unit.Routes) != 11 {
		t.Fatalf("got %d routes, want 11", len(unit.Routes))
	}
	for _, r := range unit.Routes {
		if r.Policy.Effect != apix.EffectMutation {
			t.Fatalf("%s %s effect = %v, want mutation", r.Method, r.Pattern, r.Policy.Effect)
		}
	}
	err := new(apix.Server).MountReadOnly(unit, func(string, string) bool { return true })
	refusal, ok := errors.AsType[*apix.MountError](err)
	if !ok || len(refusal.Problems) != len(unit.Routes) {
		t.Fatalf("expected a read-only refusal for every route, got %v", err)
	}
	for i, r := range unit.Routes {
		if !strings.HasPrefix(refusal.Problems[i], r.Method+" "+r.Pattern+":") {
			t.Errorf("missing refusal for %s %s in %v", r.Method, r.Pattern, refusal.Problems)
		}
	}
}
