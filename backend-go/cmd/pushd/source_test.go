package main

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devwebhook"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestLiveSourceUsesCurrentOwnerAndRecording(t *testing.T) {
	b := docstoretest.Open(t)
	ctx := t.Context()
	check := liveSource(b.Store, clock.System{})
	put := func(path string, fields map[string]any) {
		t.Helper()
		if _, err := b.Raw.Doc(path).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	const owner = "users/synthetic"
	const card = owner + "/conversations/live"
	verify := func(audio, transcript bool) {
		t.Helper()
		if got := check(ctx, "synthetic", devwebhook.AudioBytes, ""); got != audio {
			t.Fatalf("audio=%v", got)
		}
		if got := check(ctx, "synthetic", devwebhook.RealtimeTranscript, "live"); got != transcript {
			t.Fatalf("transcript=%v", got)
		}
	}
	verify(false, false)
	put(owner, map[string]any{"deleted": false})
	verify(true, false)
	row := map[string]any{"status": "in_progress", "recording": true, "id": "alias", "external_data": map[string]any{"from_segments_client_session_id": "session"}}
	put(card, row)
	verify(true, true)
	for key, value := range map[string]any{"deleted": true, "is_locked": true, "home_hidden": true, "v3_audio_erased": true, "deleted_spans": []any{1}, "sync_processing_hold": map[string]any{"held": true}} {
		row[key] = value
		put(card, row)
		verify(true, false)
		delete(row, key)
	}
	put(card, row)
	for _, id := range []string{"live", "alias", "session"} {
		path := owner + "/deleted_conversations/" + id
		put(path, map[string]any{"deleted": true})
		verify(true, false)
		if _, err := b.Raw.Doc(path).Delete(ctx); err != nil {
			t.Fatal(err)
		}
	}
	verify(true, true)
	put("account_deletions/synthetic", map[string]any{"wipe_status": "pending_deletion"})
	verify(false, false)
}
