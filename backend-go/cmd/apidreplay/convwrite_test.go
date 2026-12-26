package apidreplay

import (
	"context"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/authfences"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestLivePolls(t *testing.T) {
	var fence livepoll.EpisodeFence
	replay(t, "testdata/convwrite", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		cfg := conversationviews.ListConfig{Env: func(string) (string, bool) { return "", false }}
		cfg.ExperimentEnabled = func(_ context.Context, _ apix.Call, name string) bool {
			return name == e.Variables["OMI_RELIABILITY_EXPERIMENTS"]
		}
		fence.Store = livepoll.New(e.Docs, e.Redis, e.Clock, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), cfg, e.Variables["OMI_ENV_STAGE"])
		fence.Store.HomeOff = e.Variables["HOME_FEED_ENABLED"] == "off"
		if fence.Store.Stage == "" {
			fence.Store.Stage = "offline"
		}
		fences, err := authfences.Fences("", e.Docs, e.Clock, prometheus.NewRegistry())
		if err != nil {
			t.Fatal(err)
		}
		fence.Finish = fences[0]
		local := e.ProviderURL
		if local == "" {
			local = "http://127.0.0.1:1"
		}
		livepoll.BindReminders(fence.Store, e.Variables["FIRESTORE_PROJECT"], local)
		livepoll.BindDispatch(fence.Store, func(k string) string { return e.Variables[k] }, local)
		if e.Variables["FIREBASE_AUTH_EMULATOR_HOST"] == "127.0.0.1" && e.ProviderURL != "" {
			fence.Store.WithOwnerLookup("demo-owner", e.ProviderURL)
		} else if e.Variables["TYPESENSE_HOST"] == "127.0.0.1" {
			fence.Store.WithIndex(e.ProviderURL, "local-parity", e.Variables["TYPESENSE_CONVERSATION_INDEX_WRITES"], "5")
		}
		return convwrite.Unit(fence.Store, fence.Store, fence.Store)
	}, func(d *apitest.Deps) { d.Fences = []apix.Fence{&fence} })
}
