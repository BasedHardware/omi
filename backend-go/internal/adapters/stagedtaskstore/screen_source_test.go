package stagedtaskstore_test

import (
	"net/http"
	"strings"
	"testing"
)

// The same task captured from a conversation and from the owner's screen is one Candidate with both sources.
func TestCandidateAlsoCapturedOnScreenStays(t *testing.T) {
	b := openSources(t)
	b.mark(t)
	conversation := map[string]any{"kind": "conversation", "id": "deleted", "scope": "canonical"}
	b.candidate(t, "screen", 1, map[string]any{"source_surface": "legacy_staged", "evidence_refs": []any{
		conversation, map[string]any{"kind": "local_screen", "id": "screen-2", "scope": "device_local", "device_id": "macos_2"},
	}})
	// A memory can come from the deleted conversation itself, so it does not count.
	b.candidate(t, "memory", 2, map[string]any{"source_surface": "legacy_staged", "evidence_refs": []any{
		conversation, map[string]any{"kind": "memory_item", "id": "mem-1", "scope": "canonical"},
	}})
	b.get(t, b.http, "/v1/candidates/screen", http.StatusOK, 1)
	b.get(t, b.http, "/v1/candidates/memory", http.StatusNotFound, 1)
	b.list(t, "status=pending", 1, false, "screen")
	b.list(t, "surface=suggested", 1, false, "screen")
	if body := b.get(t, b.http, "/v1/staged-tasks", http.StatusOK, 1); !strings.Contains(body, `"id":"screen"`) || strings.Contains(body, `"id":"memory"`) {
		t.Errorf("staged tasks = %s", body)
	}
}
