package pipelinehttp

import (
	"context"
	"errors"
	"testing"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestMountAndIdentity(t *testing.T) {
	u := Unit(Ports{Stage: "dev"})
	if len(u.Routes) != 26 {
		t.Fatal(len(u.Routes))
	}
	if _, err := apitest.Mount(u, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}}); err != nil {
		t.Fatal(err)
	}
	for _, route := range u.Routes {
		c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthInternalOIDC, Scopes: []string{"wrong"}}})
		out, err := route.Handle(t.Context(), c, apix.Input{})
		if err != nil || out.Status != 403 && out.Status != 401 {
			t.Fatal(route.Pattern, out, err)
		}
	}
}

func TestAudience(t *testing.T) {
	verifier, err := apix.NewInternalOIDC(apix.OIDCConfig{Audience: "private", Invoker: "worker@example.com"}, func(_ context.Context, raw, audience string) (*idtoken.Payload, error) {
		if audience != "private" || raw != "test" {
			return nil, errors.New("invalid")
		}
		return &idtoken.Payload{Claims: map[string]any{"email": "worker@example.com", "email_verified": true}}, nil
	})
	if err != nil {
		t.Fatal(err)
	}
	auth := OIDC{"worker": verifier}
	for _, header := range []string{"Bearer test", "Bearer bad", ""} {
		p, refused := auth.Authenticate(t.Context(), apix.AuthInternalOIDC, apix.Input{Header: func(string) string { return header }})
		if header == "Bearer test" {
			if refused != nil || len(p.Scopes) != 1 || p.Scopes[0] != "worker" {
				t.Fatal(p, refused)
			}
		} else if refused == nil {
			t.Fatal("accepted invalid bearer")
		}
	}
}

func TestOIDCRoleSeparation(t *testing.T) {
	cfg := Identities{Worker: apix.OIDCConfig{Audience: "gpu", Invoker: "gpu@example.com"}, Sync: apix.OIDCConfig{Audience: "sync", Invoker: "sync@example.com"}, RecoveryAudience: "cpu", ProviderHandler: "provider"}
	auth, err := NewOIDC(cfg, func(_ context.Context, raw, audience string) (*idtoken.Payload, error) {
		if audience != "cpu" {
			return nil, errors.New("wrong audience")
		}
		return &idtoken.Payload{Claims: map[string]any{"email": raw, "email_verified": true}}, nil
	})
	if err != nil {
		t.Fatal(err)
	}
	for who, want := range map[string]string{"gpu": "shadow", "sync": "recovery"} {
		p, refused := auth.Authenticate(t.Context(), apix.AuthInternalOIDC, apix.Input{Header: func(string) string { return "Bearer " + who + "@example.com" }})
		if refused != nil || len(p.Scopes) != 1 || p.Scopes[0] != want {
			t.Fatal(p, refused)
		}
	}
}

func TestValidation(t *testing.T) {
	cases := []struct {
		path, body string
		code       int
	}{
		{batch + "pull", `{"stage":"dev","limit":0,"capacity":{}}`, 422},
		{batch + "pull", `{"stage":"dev","capacity":{"available_slots":"1","observed_at":0}}`, 422},
		{batch + "heartbeat", `{"stage":"dev","leases":[]}`, 422},
		{batch + "authorize-compute", `{"stage":"dev","leases":[{"token":"t","segment_id":"a/b"}]}`, 422},
		{batch + "fail", `{"stage":"dev","segment_id":"x","token":"t","uid":"other"}`, 422},
		{batch + "complete", `{"stage":"dev","token":"t","result":{"segment_id":"x","result_uri":"u","language_receipt":{}}}`, 422},
		{batch + "reconcile", `{"stage":"prod"}`, 409},
		{batch + "shadow-project", `{"stage":"dev","segment_id":"x","payload":[]}`, 422},
		{batch + "commit-wake", `{"stage":"dev","owner_ids":[1]}`, 422},
		{batch + "recover-quarantine", `{"stage":"dev","segment_id":"x"}`, 409},
		{batch + "provider-stt/run", `{"kind":"provider_stt","row_id":"x","wake_token":"w","uid":"z"}`, 400},
		{enrich + "run", `{"kind":"sync_reprocess","key":"bad","task_token":"a"}`, 400},
		{final, `{"job_id":"x","dispatch_generation":true}`, 200},
		{final, `{"kind":"sync_reprocess"}`, 400},
		{user + "task-presence", `{"conversation_ids":["."]}`, 422},
		{user + "with-tasks/page", `{"limit":101}`, 422},
		{user + "with-tasks/page", `{"start_date":"2026-02-01","end_date":"2026-01-01"}`, 422},
		{user + "{conversation_id}/mutations", `{"base_revision":"2026-01-01","client_mutation_id":"a","operation":{"type":"set_starred","starred":1}}`, 422},
		{v3 + "reconcile", `{"uid":"u","stage":"outline_open"}`, 422},
		{v3 + "reconcile", `{"uid":"u","finish_landed_at":"2026-01-01"}`, 422},
		{v3 + "reconcile", `{"uid":"u","trigger":"settlement_deadline"}`, 422},
		{v3 + "memory", `{"uid":"u","cid":"bad/cid"}`, 422},
		{v3 + "backfill", `{"uid":"u","run_id":"bad?","partition":0}`, 422},
		{v3 + "backfill", `{"uid":"u","run_id":"r","partition":0}`, 404},
	}
	handlers := map[string]apix.HandlerFunc{}
	for _, r := range Unit(Ports{Stage: "dev"}).Routes {
		handlers[r.Pattern] = r.Handle
	}
	for _, tc := range cases {
		t.Run(tc.path, func(t *testing.T) {
			principal := apix.Principal{Class: apix.AuthInternalOIDC, Scopes: []string{scope(tc.path)}}
			if scope(tc.path) == "" {
				principal = apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "u"}
			}
			call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: principal})
			out, err := handlers[tc.path](t.Context(), call, apix.Input{Body: []byte(tc.body), Path: func(string) string { return "c" }})
			if e, ok := errors.AsType[*apix.Error](err); ok {
				out.Status = e.Status
			} else if err != nil {
				t.Fatal(err)
			}
			if out.Status != tc.code {
				t.Fatal(out, err)
			}
		})
	}
}
