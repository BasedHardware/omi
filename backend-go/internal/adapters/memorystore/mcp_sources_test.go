package memorystore

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestMCPMemoryConversationReferences(t *testing.T) {
	raw := fields{
		"memory_id": "unrelated", "source_conversation_id": "direct", "conversation_id": nil,
		"source_type": "manual", "source_id": "unrelated",
		"provenance": []any{productRow{"kind": "conversation", "id": "origin"}, productRow{"kind": "task", "id": "unrelated"}},
		"memories":   []any{productRow{"id": "linked"}}, "memories_id": []any{"legacy"},
		"metadata": `{"content_blocks":[{"type":"conversationLink","conversation_id":"meta"}]}`,
		"content_blocks": []any{productRow{"type": "itemLink", "kind": "conversation", "id": "item"},
			productRow{"type": "captureLink", "conversation_id": "capture"}},
		"candidate": productRow{"evidence_set": productRow{"conversation_id": "envelope", "references": []any{
			productRow{"source_type": "conversation", "source_id": "source"},
			productRow{"source_type": "chat", "source_id": "unrelated", "conversation_id": "chat"},
		}}},
	}
	got := memoryConversations(raw)
	slices.Sort(got)
	if !slices.Equal(got, strings.Fields("capture chat direct envelope item legacy linked meta origin source")) {
		t.Errorf("conversation references = %v", got)
	}
}

func TestMCPMemoryMarkerReads(t *testing.T) {
	reads := 0
	b := docstoretest.OpenAccounted(t, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, _, _ string, n int) {
			if collection == "users/deleted_conversations" {
				reads += n
			}
		},
		Write: func(string, string, string) { t.Error("unexpected write") },
	})
	const uid = "owner"
	seed := func(path string, row productRow) {
		t.Helper()
		if _, err := b.Raw.Doc("users/"+uid+path).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	seed("", productRow{"data_protection_level": "e2ee"})
	row := sampleSource(uid)
	row["processing_state"] = "processed"
	row["evidence"] = []any{productRow{"evidence_id": "ev", "source_type": "conversation", "source_id": "shared",
		"conversation_id": "shared", "source_version": "1", "artifact_preservation": "preserved"}}
	for _, id := range []string{"a", "b"} {
		row["memory_id"] = id
		seed("/memory_items/"+id, row)
	}
	seed("/memories/historical", productRow{"content": "Sample", "created_at": row["captured_at"], "conversation_id": "shared"})
	// A one-result search has to check both candidates, in separate batches.
	seed("/deleted_conversations/shared", productRow{})
	q := mcpoauth.ReadQuery{Query: "sample", Limit: 1, Sort: "created_desc", Now: time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)}
	c := apitest.CallForTest(t, uid)
	codec := crypt.New(strings.Repeat("z", 32))
	seal := func(value string) string {
		t.Helper()
		encrypted, err := codec.Seal(uid, []byte(value))
		if err != nil {
			t.Fatal(err)
		}
		return encrypted
	}
	seed("/memories/indirect", productRow{"content": "Sample", "created_at": row["captured_at"], "memory_id": "shared"})
	for id, evidence := range map[string]string{
		"encrypted":  seal(`[{"source_type":"summary","conversation_id":"shared"}]`),
		"unreadable": "not-an-envelope",
		"malformed":  seal(`{}`),
	} {
		seed("/memories/"+id, productRow{"content": seal("Sample"), "created_at": row["captured_at"],
			"data_protection_level": "enhanced", "evidence": evidence})
	}
	refusing := New(b.Refusing(t, codes.PermissionDenied, "/deleted_conversations/"))
	for _, read := range []func(*Store) (productRow, error){
		func(s *Store) (productRow, error) { return s.MCPSearch(t.Context(), c, q, KeywordIndex{}) },
		func(s *Store) (productRow, error) { return s.MCPList(t.Context(), c, q, &codec, MCPCursors{}) },
	} {
		reads = 0
		out, err := read(New(b.Store))
		if rows, ok := out["memories"].([]productRow); err != nil || !ok || len(rows) != 0 || reads != 1 {
			t.Errorf("shared marker: %d reads, result %v, error %v", reads, out, err)
		}
		if out, err := read(refusing); !errors.Is(err, docstore.ErrDeletionsUnread) || out != nil {
			t.Errorf("unreadable marker: result %v, error %v", out, err)
		}
	}
}

func TestMCPHistoricalLinksStayInternal(t *testing.T) {
	codec := crypt.New(strings.Repeat("z", 32))
	const owner = "owner"
	envelope, err := codec.Seal(owner, []byte(`[{"source_type":"summary","source_id":"not-a-conversation","conversation_id":"live"}]`))
	if err != nil {
		t.Fatal(err)
	}
	row := sourceRow{legacy: true, point: memoryPoint{ID: "same"}, raw: productRow{
		"memory_id": "same", "evidence": envelope, "data_protection_level": "enhanced",
	}}
	links, ok := historicalLinks(owner, row, &codec)
	if !ok || !slices.Equal(links, []string{"live"}) || row.raw["evidence"] != envelope {
		t.Fatal("expected the conversation alone, without changing the projection input")
	}
	if _, ok := historicalLinks("another", row, &codec); ok {
		t.Fatal("unreadable refs must not be treated as a detached memory")
	}
	row.raw = productRow{"memory_id": "same"}
	if links, ok := historicalLinks(owner, row, &codec); !ok || len(links) != 0 {
		t.Fatal("a normalized ID does not link a detached memory to its source")
	}
}
