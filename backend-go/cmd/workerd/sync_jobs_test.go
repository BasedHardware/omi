package main

import (
	"context"
	"errors"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncjobs"
)

func TestSyncJobsSelectionAndOIDC(t *testing.T) {
	t.Parallel()
	env := map[string]string{"SYNC_TASKS_INVOKER_SA": "sender", "SYNC_TASKS_OIDC_AUDIENCE": "sender-aud"}
	lookup := func(k string) (string, bool) { v, ok := env[k]; return v, ok }
	validate := func(_ context.Context, token, aud string) (*idtoken.Payload, error) {
		if aud != "worker-aud" {
			t.Fatal("wrong audience")
		}
		claims := map[string]any{"email": "caller", "email_verified": true}
		p := &idtoken.Payload{Issuer: "https://accounts.google.com", Claims: claims}
		switch token {
		case "other":
			claims["email"] = "other"
		case "unverified":
			claims["email_verified"] = false
		case "wrong-issuer":
			p.Issuer = "example.org"
		case "valid":
		default:
			return nil, errors.New("invalid")
		}
		return p, nil
	}
	var cfg config
	if err := cfg.readSyncJobs(lookup, validate); cfg.syncJobs != nil || err != nil {
		t.Fatal("sender config mounted receiver")
	}
	env["WORKER_SYNC_JOBS_AUDIENCE"] = "worker-aud"
	if err := cfg.readSyncJobs(lookup, validate); err == nil {
		t.Fatal("partial config accepted")
	}
	env["WORKER_SYNC_JOBS_CALLER"] = "caller"
	for mode, want := range map[string]int{"legacy": 409, "active": 409, "standby": 503, "unknown": 503} {
		env["SYNC_LEDGER_FENCE_MODE"] = mode
		err := cfg.readSyncJobs(lookup, validate)
		if err != nil {
			t.Fatal(err)
		}
		for auth, code := range map[string]int{"": 403, "Bearer bad": 403, "Bearer other": 403, "Bearer wrong-issuer": 403, "Bearer unverified": 403, "Bearer valid": want} {
			r := httptest.NewRequestWithContext(t.Context(), "POST", syncjobs.Path, strings.NewReader(`{"kind":"sync_reprocess","key":"key","task_token":"token"}`))
			r.Header.Set("Authorization", auth)
			w := httptest.NewRecorder()
			cfg.syncJobs.ServeHTTP(w, r)
			if w.Code != code {
				t.Fatalf("%s %s: %d", mode, auth, w.Code)
			}
		}
	}
}
