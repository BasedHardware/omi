package reviewwire

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestFailedDeviceReadDoesNotHideHistory(t *testing.T) {
	b := docstoretest.Open(t)
	const owner = "uid-test-devices"
	if _, err := b.Raw.Doc("users/"+owner+"/client_devices/ready").Set(t.Context(), map[string]any{
		"platform": "ios", "app_version": "2.0.0",
	}); err != nil {
		t.Fatal(err)
	}
	rule := historygate.Settings{MinVersion: map[string]historygate.Version{"ios": {1}}}
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	checked := false
	err := b.Store.ReadTenant(ctx, apitest.CallForTest(t, owner), func(tx docstore.TenantReadTx) error {
		if !readyDevice(tx, rule) {
			t.Error("expected a ready device before cancellation")
		}
		cancel()
		if readyDevice(tx, rule) {
			t.Error("a failed device query must leave history visible")
		}
		checked = true
		return ctx.Err()
	})
	if err == nil || !checked {
		t.Fatalf("expected cancelled read, checked=%v err=%v", checked, err)
	}
}

func TestHeldCardPassesPresentationButFailsEntityVisibility(t *testing.T) {
	b := docstoretest.Open(t)
	const owner = "uid-test-page"
	now := time.Date(2026, 1, 2, 3, 0, 0, 0, time.UTC)
	for key, fields := range map[string]map[string]any{
		"workstreams/w":     {"title": "Project"},
		"knowledge_nodes/w": {"conversation_ids": []string{"held"}},
		// Without discarded=false the row can only enter through the by-ID read.
		"conversations/held": {
			"status": "completed", "record_lane_owner": "batch_live_v1",
			"started_at": now.Add(-time.Minute), "finished_at": now.Add(-40 * time.Second),
			"episode_transcription_deadline_at": now.Add(time.Hour),
		},
	} {
		if _, err := b.Raw.Doc("users/"+owner+"/"+key).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	reader := Reader(b.Store, clock.Fixed{T: now}, "synthetic-test-encryption-secret", 1536, 10*time.Second)
	visible := reader.CardVisible
	var presented, rechecked bool
	reader.CardVisible = func(row map[string]any, presentation bool) (bool, error) {
		ok, err := visible(row, presentation)
		if presentation {
			presented = ok
		} else {
			rechecked = !ok
		}
		return ok, err
	}
	_, partial, err := reader.EntityPage(t.Context(), apitest.CallForTest(t, owner), "w", "", "")
	if err != nil || partial || !presented || !rechecked {
		t.Fatalf("presented=%v rechecked=%v partial=%v err=%v", presented, rechecked, partial, err)
	}
}
