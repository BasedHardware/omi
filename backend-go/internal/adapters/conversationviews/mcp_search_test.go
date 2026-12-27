package conversationviews

import (
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/transcriptparts"
)

func TestSearchResumesBeforeLargeTranscript(t *testing.T) {
	b := docstoretest.Open(t)
	key := strings.Repeat("s", 32)
	codec := crypt.New(key)
	store := New(b.Store, codec).WithMCPSearchCursor(key, time.Hour)
	c := apitest.CallForTest(t, ownerID)
	q := mcpoauth.ReadQuery{Now: time.Now(), Limit: 10, Query: "needle", Zone: "UTC"}
	seed := func(id string, age time.Duration, data any) {
		seedDetail(t, b, id, mcpDoc{"created_at": q.Now.Add(-age), "status": "completed", "discarded": false, "transcript_segments": data, "data_protection_level": "enhanced"})
	}
	lines := make([]any, 48*96+1)
	for i := range lines {
		lines[i] = mcpDoc{"start": i, "end": i + 1, "text": "word"}
	}
	lines[len(lines)-1] = mcpDoc{"text": "needle", "start": len(lines), "end": len(lines) + 1}
	write, err := transcriptparts.Prepare(codec, ownerID, "big", lines, nil, q.Now)
	if err != nil {
		t.Fatal(err)
	}
	if len(write.Blobs) != 48 {
		t.Fatal("fixture must fill a fresh page")
	}
	for id, blob := range write.Blobs {
		if _, err = b.Raw.Doc("users/"+ownerID+"/conversations/big/transcript_parts/"+id).Set(t.Context(), mcpDoc{"blob": blob}); err != nil {
			t.Fatal(err)
		}
	}
	seed("new", 0, nil)
	seed("big", time.Hour, write.Manifest)
	seed("old", 2*time.Hour, nil)
	first, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || first["examined"] != 1 || first["unreadable"] != 0 || first["complete"] != false {
		t.Fatalf("prefix %v %v", first, err)
	}
	q.Cursor = mcpValue[string](first["next_cursor"])
	second, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || second["examined"] != 1 || second["unreadable"] != 0 || second["complete"] != false || len(mcpValue[[]mcpDoc](second["matches"])) != 1 || second["next_cursor"] == q.Cursor {
		t.Fatalf("resume %v %v", second, err)
	}
	q.Cursor = mcpValue[string](second["next_cursor"])
	last, err := store.MCPLiteral(t.Context(), c, q)
	if err != nil || last["complete"] != true || last["examined"] != 1 || last["next_cursor"] != nil {
		t.Fatalf("tail %v %v", last, err)
	}
	seed("huge", -time.Hour, mcpDoc{"format": multipartFormat, "body_codec": transcriptparts.BodyCodec, "parts": make([]any, 49)})
	q.Cursor = ""
	result, err := store.MCPLiteral(t.Context(), c, q)
	if e, ok := errors.AsType[*apix.Error](err); !ok || e.Status != 503 || result != nil {
		t.Fatalf("no progress %v %v", result, err)
	}
}
