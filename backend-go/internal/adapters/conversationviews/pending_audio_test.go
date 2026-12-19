package conversationviews

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/homemode"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func audioFixture(t *testing.T, enabled bool) listFixture {
	t.Helper()
	f := newListFixture(t, clock.Fixed{T: listNow}, func(c *ListConfig) {
		c.Caches = homemode.NewCaches()
		c.Env = func(key string) (string, bool) {
			if key == homemode.EnvV3Stage {
				return "all", true
			}
			return "", false
		}
		c.Redis = func(context.Context, string) (bool, error) { return true, nil }
		c.ExperimentEnabled = func(_ context.Context, call apix.Call, key string) bool {
			if call.Tenant() != ownerID || key != "pending_audio_card" {
				t.Errorf("unexpected experiment lookup")
			}
			return enabled
		}
	})
	f.store.batchStage = "dev"
	return f
}

func (f listFixture) audioJob(owner, id string, unit map[string]any) {
	f.t.Helper()
	row := maps.Clone(unit)
	row["owner_key"] = fmt.Sprintf("%x", sha256.Sum256([]byte(owner)))
	row["merge_pending"], row["segment_id"] = true, id
	if _, err := f.bench.Raw.Doc("batch_pipeline_dev_jobs/"+id).Set(f.t.Context(), row); err != nil {
		f.t.Fatal(err)
	}
}

func (f listFixture) phoneDetail(id, platform string) *httptest.ResponseRecorder {
	f.t.Helper()
	req := httptest.NewRequestWithContext(f.t.Context(), http.MethodGet, "/v1/conversations/"+id, nil)
	req.Header.Set("Authorization", apitest.Bearer(ownerID))
	req.Header.Set("X-App-Platform", platform)
	res := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(res, req)
	return res
}

// The real FastAPI route and response model, recorded in testdata/pending_audio_oracle.py.
func TestPendingAudioPythonDetail(t *testing.T) {
	var oracle struct {
		Unit  map[string]any `json:"unit"`
		Cases map[string]struct {
			ID     string `json:"id"`
			Body   string `json:"body"`
			Retry  string `json:"retry"`
			Status int    `json:"status"`
		} `json:"cases"`
	}
	raw, err := os.ReadFile("testdata/pending_audio.json")
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(raw, &oracle); err != nil || len(oracle.Cases) != 7 {
		t.Fatalf("pending audio oracle: %v, %d cases", err, len(oracle.Cases))
	}
	for name, want := range oracle.Cases {
		t.Run(name, func(t *testing.T) {
			f := audioFixture(t, name != "disabled")
			if name == "step_off" {
				f.store.list.cfg.Home["HOME_STEP_PROJECTION"] = "off"
			}
			if name != "absent" {
				f.audioJob(ownerID, "mine", oracle.Unit)
			}
			f.audioJob("another-owner", "theirs", oracle.Unit)
			if name == "read_failure" {
				// Fail the actual Firestore read without taking down the shared emulator.
				closed, err := docstore.Open(t.Context(), docstore.Config{Project: "demo-closed", Emulator: os.Getenv(docstoretest.HostEnv)})
				if err != nil {
					t.Fatal(err)
				}
				if err := closed.Close(); err != nil {
					t.Fatal(err)
				}
				f.store.docs = closed
			} else {
				f.store.docs, _ = meteredStore(t, f.bench) // also fails on any write
			}
			got := f.phoneDetail(want.ID, "iOS")
			if got.Code != want.Status || got.Header().Get("Retry-After") != want.Retry || got.Body.String() != want.Body {
				t.Fatalf("Go: %d retry %q %s\nPython: %d retry %q %s", got.Code, got.Header().Get("Retry-After"), got.Body, want.Status, want.Retry, want.Body)
			}
		})
	}
}

func TestPendingAudioWindowsAndFallback(t *testing.T) {
	t.Parallel()
	f := audioFixture(t, true)
	id := pendingAudioCardID(ownerID)
	f.audioJob(ownerID, "waiting", map[string]any{"capture_at": listNow.Unix() - 900, "duration_seconds": 60, "state": "leased"})
	f.capture("ignored", listNow.Add(-15*time.Minute), map[string]any{"v3_derived": true, "recording": true})
	if res := f.phoneDetail(id, " Android "); res.Code != 200 {
		t.Fatalf("recording: %d %s", res.Code, res.Body)
	}
	f.capture("hidden", listNow.Add(-17*time.Minute), map[string]any{"v3_derived": true, "home_hidden": true})
	if res := f.phoneDetail(id, "android"); res.Code != 404 {
		t.Fatalf("nearby open window: %d %s", res.Code, res.Body)
	}
	// Non-phone, disabled and held-out reads resolve the real document, even at this id.
	f.capture(id, listNow.Add(-time.Hour), nil)
	if res := f.phoneDetail(id, "macos"); res.Code != 200 {
		t.Fatalf("desktop: %d %s", res.Code, res.Body)
	}
	if _, err := f.bench.Raw.Doc("rollout_cohorts/"+ownerID).Set(t.Context(), map[string]any{
		"cohorts": map[string]any{"local": map[string]any{"conversations-v3-holdout": true}},
	}); err != nil {
		t.Fatal(err)
	}
	f.store.list.cfg.Caches = homemode.NewCaches()
	if res := f.phoneDetail(id, "ios"); res.Code != 200 {
		t.Fatalf("holdout: %d %s", res.Code, res.Body)
	}
	f.store.list.cfg.ExperimentEnabled = nil
	if res := f.phoneDetail(id, "ios"); res.Code != 200 {
		t.Fatalf("off: %d %s", res.Code, res.Body)
	}
}

func TestPendingAudioWaitingAndStretch(t *testing.T) {
	t.Parallel()
	for _, state := range []string{"ready", "leased", "retry", "provider_pending", "provider_running"} {
		if !audioWaiting(map[string]any{"state": state}) {
			t.Errorf("excluded %s", state)
		}
	}
	for _, row := range []map[string]any{
		{"state": "allowance_held"}, {"state": "result_ready"}, {"state": "ready", "compute_decision": map[string]any{"outcome": "held"}},
		{"state": "ready", "recovery_state": "held"}, {"state": "ready", "recovery_state": "failed_held"}, {"state": "ready", "recovery_state": "cancelled"},
	} {
		if audioWaiting(row) {
			t.Errorf("included %v", row)
		}
	}
	units := map[audioUnit]bool{
		{100, 30, 160}: true, {430, 30, 450}: true, {445, 0, 530}: true,
		{800, 60, 890}: true, {450, 60, 999}: false,
	}
	if got := newestAudioStretch(units, 979); got != (audioStretch{100, 460, 60, 530}) {
		t.Errorf("join, quiet or arrival: %+v", got)
	}
	if got := newestAudioStretch(units, 980); got != (audioStretch{800, 860, 60, 890}) {
		t.Errorf("quiet boundary: %+v", got)
	}
}
