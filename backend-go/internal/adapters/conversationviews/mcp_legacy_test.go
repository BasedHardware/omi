package conversationviews

import (
	"errors"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// The MCP list and detail hide the same empty pre-checkpoint recordings Python hides.
func TestMCPHidesEmptyLegacyRecordings(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	now := time.Now().UTC().Truncate(time.Second)
	shown := map[string]mcpDoc{
		"projected":  {"record_projection_revision": int64(1)},
		"checkpoint": {"go_recording_state": "visible"},
		"starred":    {"starred": true},
		"titled":     {"structured": mcpDoc{"title": "Garden plans"}},
	}
	hidden := map[string]mcpDoc{
		"empty":       {},
		"placeholder": {"structured": mcpDoc{"title": "Discussion notes"}},
	}
	// An in-progress placeholder whose wait ran out is settled; a Go checkpoint owns its own row.
	waiting := func(change mcpDoc) mcpDoc {
		f := mcpDoc{"status": "in_progress", "has_content": false, "server_batch_audio_received": true,
			"episode_transcription_pending_at":  now.Add(-25 * time.Hour),
			"episode_transcription_deadline_at": now.Add(-23 * time.Hour)}
		maps.Copy(f, change)
		return f
	}
	hidden["expired"] = waiting(nil)
	live := map[string]mcpDoc{
		"go-owned": waiting(mcpDoc{"go_recording_state": "open"}),
		"arriving": waiting(mcpDoc{"has_content": true}),
	}
	for _, set := range []map[string]mcpDoc{shown, hidden, live} {
		for id, change := range set {
			f := mcpDoc{"discarded": false, "status": "completed", "record_lane_owner": "batch_live_v1",
				"structured": mcpDoc{}, "started_at": now.Add(-72 * time.Hour), "finished_at": now.Add(-71 * time.Hour)}
			for k, v := range change {
				f[k] = v
			}
			seedDetail(t, b, id, f)
		}
	}
	q := mcpoauth.ReadQuery{Now: now, Zone: "UTC", Limit: 20}
	page, err := store.MCPList(t.Context(), call, q)
	if err != nil {
		t.Fatal(err)
	}
	cards := mcpValue[[]mcpDoc](page["conversations"])
	if len(cards) != len(shown) {
		t.Errorf("listed %d, want %d: %v", len(cards), len(shown), cards)
	}
	for _, card := range cards {
		if id := mcpValue[string](card["id"]); shown[id] == nil {
			t.Errorf("listed %q", id)
		}
	}
	q.MaxSegments, q.MaxChars = 10, 1000
	maps.Copy(shown, live) // The list serves completed rows only; detail serves these too.
	for id := range shown {
		q.ID = id
		if _, err := store.MCPDetail(t.Context(), call, q); err != nil {
			t.Errorf("detail %q: %v", id, err)
		}
	}
	for id := range hidden {
		q.ID = id
		_, err := store.MCPDetail(t.Context(), call, q)
		if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != 404 {
			t.Errorf("detail %q: %v, want 404", id, err)
		}
	}
}
