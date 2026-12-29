package integrationsstore_test

import (
	"bytes"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestProofSwitchRefreshesAfterOneMinute(t *testing.T) {
	bench := docstoretest.Open(t)
	ctx := t.Context()
	clk := &clock.Fixed{T: time.Unix(1800000000, 0)}
	env := map[string]string{"OMI_MESSAGING_CHANNEL_POLICY": `{"telegram":{"enabled":true,"cohort":"*"}}`, "OMI_MESSAGING_KILL_SWITCH_DOC": "config/messaging"}
	mint := integrationsstore.ProofMinter(bench.Store, clk, func(key string) (string, bool) { v, ok := env[key]; return v, ok }, bytes.NewReader(make([]byte, 24)))
	call := apitest.CallForTest(t, owner)
	req := integrationstail.LinkRequest{Channel: "telegram", Provider: "demo", Kind: "token"}
	user := map[string]any{"subscription": map[string]any{"plan": "operator", "status": "active", "current_period_end": int64(2000000000)}}
	if _, err := bench.Raw.Doc("users/"+owner).Set(ctx, user); err != nil {
		t.Fatal(err)
	}
	for _, delta := range []time.Duration{0, 59 * time.Second} {
		clk.T = clk.T.Add(delta)
		_, err := mint(ctx, call, req)
		if response, ok := errors.AsType[*apix.Error](err); !ok || response.Status != 403 {
			t.Fatalf("expected channel refusal, got %v", err)
		}
		if _, err := bench.Raw.Doc("config/messaging").Set(ctx, map[string]any{"telegram": true}); err != nil {
			t.Fatal(err)
		}
	}
	clk.T = clk.T.Add(time.Second)
	if _, err := mint(ctx, call, req); err != nil {
		t.Fatal(err)
	}
}
