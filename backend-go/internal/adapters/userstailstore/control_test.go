package userstailstore

import (
	"errors"
	"fmt"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestControl(t *testing.T) {
	h := setup(t, false)
	const path = "GET /v1/account/cutover/control"
	const ref = "/account_cutover/state"
	h.check(t, path, "", 200, `"state":"legacy"`)
	h.seed(t, ref, doc{"uid": owner, "state": "migrating", "checkpoint_phase": "inventory"})
	h.check(t, path, "", 200, `"client_action":"migration_maintenance"`)
	h.check(t, path, "", 200, "force_upgrade", "X-App-Platform", "ios", "X-App-Version", "1+11")
	h.check(t, path, "", 200, "migration_maintenance", "X-App-Platform", "ios", "X-App-Build", "12")
	h.seed(t, ref, doc{"uid": owner, "state": "rolled_back_stranded"})
	h.check(t, path, "", 200, "quarantine")
	h.seed(t, ref, doc{"uid": "wrong", "state": "legacy"})
	h.check(t, path, "", 503, "account_cutover_state_unavailable")
	h.seed(t, ref, doc{"uid": owner, "state": "unknown"})
	h.check(t, path, "", 503, "retryable")
}

func TestBudget(t *testing.T) {
	h := setup(t, false)
	const capability = "X-Omi-Held-Content"
	const read = "GET budget-choice"
	const write = "PUT budget-choice"
	const choice = `{"period":"2026-01","choice":"on_device"}`
	h.check(t, read, "", 404, "held_content_unavailable")
	h.check(t, read, "", 200, `"ask":true`, capability, "1")
	h.check(t, write, choice, 409, "budget_not_exhausted", capability, "1", "X-App-Platform", "managed")
	h.check(t, write, strings.Replace(choice, "2026", "2025", 1), 409, "budget_period_changed", capability, "1")
	for range 2 {
		h.check(t, write, choice, 200, `"ask":false`, capability, "1")
	}
	h.check(t, write, strings.Replace(choice, "on_device", "upgrade", 1), 409, "choice_already_recorded", capability, "1")
	h.check(t, read, "", 200, `"state":"on_device"`, capability, "1")
	h.check(t, read, "", 200, `"choice":null`, capability, "1", "Authorization", apitest.Bearer("other-tenant"))
}

func TestConcurrentChoice(t *testing.T) {
	h := setup(t, false)
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
	var wg sync.WaitGroup
	errs := make(chan error, 2)
	for _, v := range []string{"upgrade", "on_device"} {
		wg.Go(func() {
			_, err := h.store.Choice(ctx, c, "2026-01", &userstail.Choice{Period: "2026-01", Value: v})
			errs <- err
		})
	}
	wg.Wait()
	close(errs)
	conflicts := 0
	for err := range errs {
		if err == nil {
			continue
		}
		var e *apix.Error
		if !errors.As(err, &e) || e.Status != 409 {
			t.Fatal(err)
		}
		conflicts++
	}
	if conflicts != 1 {
		t.Fatal(conflicts)
	}
}

func TestEvidence(t *testing.T) {
	h := setup(t, false)
	const request = "POST /v1/capture/boundary-evidence"
	const signal = `[{"kind":"phone_call","started_at":"2026-01-02T01:00:00","external_id":"call","title":"private"}]`
	h.check(t, request, signal, 200, `"stored":1`)
	h.check(t, request, signal, 200, `"stored":0`)
	h.check(t, request, strings.Replace(signal, "01:00", "02:00", 1), 409, "identity conflict")
	entries := field[doc](h.read(t, "/capture_boundary_state/v1"), "entries")
	if len(entries) != 1 {
		t.Fatal(entries)
	}
	for k := range entries {
		content := field[string](h.read(t, "/capture_boundary_signals/"+k), "content")
		if content == "" || strings.Contains(content, "private") {
			t.Fatal("unsealed content")
		}
		if _, err := h.store.Codec.Open("different-owner", content); err == nil {
			t.Fatal("wrong owner opened envelope")
		}
	}
	h.check(t, request, strings.Replace(signal, "private", strings.Repeat("x", 262145), 1), 413, "too large")
	for i := range 128 {
		entries[fmt.Sprint(i)] = doc{"ended_at": nil}
	}
	h.seed(t, "/capture_boundary_state/v1", doc{"entries": entries})
	h.check(t, request, strings.Replace(signal, `"external_id":"call"`, `"external_id":"another"`, 1), 409, "capacity reached")
}

func TestValidation(t *testing.T) {
	h := setup(t, false)
	for _, tc := range []struct{ path, body string }{
		{"POST private-cloud-sync", ""}, {"POST training-data-opt-in?enable_cloud_sync=x", ""}, {"DELETE people/x/speech-samples/abc", ""},
		{"PUT preferences/app", ""}, {"POST migration/requests", "{}"}, {"GET migration/requests", ""}, {"POST migration/batch-requests", `{"requests":[{}]}`},
		{"POST migration/requests/data-protection-level/finalize", "{}"}, {"POST me/byok-active", "{}"}, {"POST processing-backlog/process", ""},
		{"GET export?stream=maybe", ""}, {"POST me/llm-usage", `{"cost_usd":-1}`}, {"POST client-state", `{"session_id":"!"}`},
		{"PUT budget-choice", `{"choice":"upgrade","period":"2026-01","dont_ask_again":1}`},
		{"PUT budget-choice", `{"choice":"upgrade","period":"2026-01","extra":1}`},
		{"POST /v1/capture/boundary-evidence", `[{"kind":"phone_call","started_at":"2026-01-02T00:00:00Z","ended_at":"2026-01-01T00:00:00Z"}]`},
		{"POST /v1/capture/boundary-evidence", `[{}]`},
	} {
		h.check(t, tc.path, tc.body, 422, "detail", "X-Omi-Held-Content", "1")
	}
	h.check(t, "GET onboarding", "", 401, "", "Authorization", "")
	h.check(t, "POST me/byok-active", `{"fingerprints":{"deepgram":"x"}}`, 400, "At least one")
	h.check(t, "POST migration/requests", `{"target_level":"standard"}`, 400, "Invalid target_level")
	h.check(t, "POST migration/requests", `{"target_level":"standard","type":"memory","id":"m"}`, 400, "Invalid target_level")
}
