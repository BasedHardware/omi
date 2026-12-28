package adminopstail

import (
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestInventory(t *testing.T) {
	if _, err := Unit(Ports{}); err == nil {
		t.Fatal("empty ports mounted")
	}
	covered := []string{
		"GET /v1/admin/fair-use/flagged",
		"GET /v1/admin/fair-use/user/{uid}",
		"GET /v1/admin/fair-use/case/{case_ref}",
		"GET /v1/fair-use/case/{case_ref}/status",
		"GET /v1/fair-use/status",
		"GET /v1/admin/feedback/reports",
		"GET /v1/admin/feedback/reports/{report_date}",
		"GET /v1/admin/feedback/events/{event_id}/context",
		"GET /v1/admin/device-diagnostics/{ticket}",
		"POST /v1/admin/chunk-diagnostics/lookup",
		"POST /v1/dream/runs",
		"GET /v1/support/lookup", "GET /v1/support/trace",
	}
	seen := map[string]bool{}
	for _, key := range covered {
		seen[key] = true
	}
	u := Declaration()
	if len(u.Routes) != 35 {
		t.Fatal(len(u.Routes))
	}
	for _, r := range u.Routes {
		if strings.HasSuffix(r.Pattern, "-diagnostics") {
			name, count := "memories:modify", 120
			if strings.Contains(r.Pattern, "chunk") {
				name, count = "diagnostics:chunk-upload", 96
			}
			if r.Policy.RateLimit != (apix.RateLimit{Name: name, Subject: apix.SubjectUID, Max: count, Window: time.Hour, Outage: apix.OutageAllow}) {
				t.Fatal(r.Pattern, r.Policy.RateLimit)
			}
		}
		key := r.Method + " " + r.Pattern
		if seen[key] || r.Handle != nil {
			t.Fatal(key)
		}
		seen[key] = true
	}
}

func TestScope(t *testing.T) {
	for _, e := range inventory() {
		if e.auth != apix.AuthInternalOIDC {
			continue
		}
		for _, scope := range []string{"tasks", "census", ""} {
			c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: e.auth, Scopes: []string{scope}}})
			want := scope != "" && (scope == "census") == strings.Contains(e.path, "pipeline-ledger")
			if e.authorized(c) != want {
				t.Fatalf("%s %s", e.name, scope)
			}
		}
	}
}

func TestValidation(t *testing.T) {
	tests := []struct {
		name, body, query string
		status            int
	}{
		{"stage", "", "", 422}, {"stage", "", "bad", 400}, {"lifecycle", "", "", 422}, {"lifecycle", "", " ", 400},
		{"runs", "", "21", 422}, {"prompts", "", "bad", 422}, {"channel", `{"release_channel":"dev","app_build":0}`, "", 422},
		{"channel", `{"release_channel":"dev","extra":1}`, "", 422},
		{"bundle", `{"bundle_base64":"!"}`, "", 400}, {"bundle", `{"bundle_base64":"e30="}`, "", 400},
		{"chunk", `{"secret":"sensitive"}`, "", 422}, {"submit", `{"platform":"android","version":"1.2.3","submitted_at":"2026-01-01T00:00:00Z"}`, "", 422},
		{"submit", `{"platform":"ios","version":"1.02.3","submitted_at":"2026-01-01T00:00:00Z"}`, "", 422},
		{"census", "", "NaN", 422}, {"explain", "", "bad/owner", 422}, {"resolveAccount", "", "*,", 422},
		{"trace", "", "2025-01-01", 422}, {"conversation", "", "", 403}, {"retention", "", "2025-15", 422},
		{"grant", `{"hours":1,"seconds":3}`, "", 422}, {"revoke", `{"grant_id":""}`, "", 422},
		{"release", `{"apply":true}`, "", 422}, {"place", `{"other":true}`, "", 422},
		{"exportAccount", `{"approval_note_id":"a","url_days":8}`, "", 422}, {"exportAccount", `{}`, "", 422},
		{"cancel", `{"all_legacy":true}`, "", 422}, {"cancel", `{"job_ids":["a"],"all_legacy":true,"expected_count":1}`, "", 422},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			e := find(t, tt.name)
			in := apix.Input{Header: func(name string) string {
				if name == "Content-Type" {
					return "application/json"
				}
				return "operator"
			}, Path: func(string) string { return "owner" }, Body: []byte(tt.body),
				Query: func(key string) []string {
					if key == "limit" && tt.name == "lifecycle" {
						return nil
					}
					if tt.query == "" {
						return nil
					}
					return []string{tt.query}
				}}
			_, err := e.decode(in)
			if err == nil || err.Status != tt.status {
				t.Fatalf("want %d got %v", tt.status, err)
			}
		})
	}
}

func find(t *testing.T, name string) endpoint {
	t.Helper()
	for _, e := range inventory() {
		if e.name == name {
			return e
		}
	}
	t.Fatal(name)
	return endpoint{}
}

func TestTechnicalReport(t *testing.T) {
	const page = `{"version":1,"window":40908,"observed_ms":1767225600000,"since_ms":1767225599000,"platform":"ios","report_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","page":0,"pages":1,"omitted":0,"health":{},"chunks":[]}`
	for _, tt := range []struct {
		old, newValue string
		ok            bool
	}{
		{"{}", "{}", true}, {"{}", `{"battery_min":101}`, false}, {"{}", `{"notes":"private"}`, false},
		{`"page":0`, `"page":1`, false}, {"40908", "40907", false}, {"1767225599000", "1767225600010", false},
		{"[]", `[{"key":"bad"}]`, false},
	} {
		var q request
		if err := q.chunkInput([]byte(strings.Replace(page, tt.old, tt.newValue, 1))); (err == nil) != tt.ok {
			t.Errorf("%s: %v", tt.newValue, err)
		}
	}
}

func TestRollout(t *testing.T) {
	docs := []Object{{"id": "z", "type": "stars", "question": "z"}, {"id": "a", "type": "choice", "question": "a", "options": []any{1, 2, 3, 4, 5, 6, 7}, "audience": Object{"channels": []any{"stable"}, "min_build": int64(7)}}, {"id": "excluded", "type": "nps", "question": "hidden", "audience": Object{"rollout_pct": int64(0)}}}
	out := prompts(docs, "owner", "stable", 7)
	if len(out) != 2 || out[0]["id"] != "a" || len(prompts(docs, "owner", "beta", 7)) != 1 || len(prompts(docs, "owner", "stable", 6)) != 1 {
		t.Fatal(out)
	}
	options, ok := out[0]["options"].([]string)
	if !ok || len(options) != 6 {
		t.Fatal(options)
	}
}

func TestHalfHour(t *testing.T) {
	p := Ports{Config: Config{HalfHourDisabled: true}}
	tick := schedulerTick(apix.Input{Header: func(key string) string {
		if key == "X-CloudScheduler-JobName" {
			return "dream-agent-sweep-hourly"
		}
		return "2026-01-01T00:30:00Z"
	}})
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{})
	out, err := p.drain(t.Context(), c, tick)
	if err != nil || out["skipped"] != "half_hour_disabled" {
		t.Fatal(out, err)
	}
	if _, err := p.verify(apix.Input{Header: func(string) string { return "" }}, time.Time{}); err == nil {
		t.Fatal("missing secret accepted")
	}
}
