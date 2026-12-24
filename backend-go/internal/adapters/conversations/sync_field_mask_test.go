package conversations

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
)

func TestSyncSourceProjectionKeepsTheStoredArrival(t *testing.T) {
	t.Parallel()
	arrival := time.Date(2026, 1, 1, 12, 0, 0, 0, time.UTC)
	later := arrival.Add(time.Hour)
	source := &finalization.SyncSourceProjection{ArrivalAt: &later}
	fields, _ := finalizationFields(map[string]any{"arrival_at": arrival}, Finalization{SyncSourceProjection: source})
	if _, staged := fields["arrival_at"]; staged {
		t.Fatal("staged a replacement for the existing intake arrival")
	}
	fields, _ = finalizationFields(nil, Finalization{SyncSourceProjection: source})
	if fields["arrival_at"] != &later {
		t.Fatalf("missing trusted reference arrival: %v", fields["arrival_at"])
	}
	source.ArrivalAt = nil
	fields, _ = finalizationFields(nil, Finalization{SyncSourceProjection: source})
	if _, staged := fields["arrival_at"]; staged {
		t.Fatal("staged a null arrival for an unstamped legacy row")
	}
}

func TestSyncFieldMaskRelevance(t *testing.T) {
	t.Parallel()
	fields := make(map[string]any)
	if err := stageSyncDefaults(fields, nil); err != nil {
		t.Fatal(err)
	}
	if value, present := fields["sync_relevance"]; !present || value != nil {
		t.Fatalf("expected explicit null sync_relevance, got %v (present: %v)", value, present)
	}

	for _, hint := range []any{nil, "keep", "review"} {
		fields := make(map[string]any)
		if err := stageSyncDefaults(fields, map[string]any{"sync_relevance": hint}); err != nil {
			t.Fatal(err)
		}
		if _, changed := fields["sync_relevance"]; changed {
			t.Errorf("staged an update over existing sync_relevance %v", hint)
		}
	}
}

func TestSyncFieldMaskAppOutputs(t *testing.T) {
	t.Parallel()
	fields := make(map[string]any)
	if err := stageSyncDefaults(fields, nil); err != nil {
		t.Fatal(err)
	}
	if value, ok := fields["app_id"]; !ok || value != nil {
		t.Fatalf("expected explicit null app_id, got %v (present: %v)", value, ok)
	}
	for _, key := range []string{"apps_results", "suggested_summarization_apps"} {
		if values, ok := fields[key].([]any); !ok || len(values) != 0 {
			t.Errorf("expected empty %s, got %#v", key, fields[key])
		}
	}
	if values, ok := fields["plugins_results"].([]map[string]any); !ok || len(values) != 0 {
		t.Errorf("expected empty legacy results, got %#v", fields["plugins_results"])
	}

	stored := map[string]any{
		"app_id":                       "selected-app",
		"apps_results":                 []any{map[string]any{"app_id": "selected-app", "content": "summary"}},
		"suggested_summarization_apps": []any{"suggested-app"},
	}
	fields = make(map[string]any)
	if err := stageSyncDefaults(fields, stored); err != nil {
		t.Fatal(err)
	}
	for key := range stored {
		if _, changed := fields[key]; changed {
			t.Errorf("overwrote stored %s", key)
		}
	}
	mirror, ok := fields["plugins_results"].([]map[string]any)
	if !ok || len(mirror) != 1 || mirror[0]["plugin_id"] != "selected-app" || mirror[0]["content"] != "summary" {
		t.Errorf("wrong legacy results %#v", fields["plugins_results"])
	}
}

func TestSyncFieldMaskLeavesAMissingCloudSyncFlagMissing(t *testing.T) {
	t.Parallel()
	for name, row := range map[string]map[string]any{"missing": nil, "on": {"private_cloud_sync_enabled": true}} {
		fields := make(map[string]any)
		if err := stageSyncDefaults(fields, row); err != nil {
			t.Fatal(err)
		}
		if value, staged := fields["private_cloud_sync_enabled"]; staged {
			t.Errorf("%s: staged %v", name, value)
		}
	}
}
