package chatsessionstore

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestDeleteSessionAttachments(t *testing.T) {
	t.Parallel()
	b, store, call, now := fixture(t, nil)
	var ids []string
	for i := range 31 {
		id := fmt.Sprintf("file-%02d", i)
		ids = append(ids, id)
		put(t, b, owner, "/files/"+id, map[string]any{"id": id, "document_text": "private"})
	}
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"file_ids": append(ids, "missing")})
	put(t, b, owner, "/messages/target", message("target", now, nil))
	put(t, b, owner, "/chat_sessions/s2", map[string]any{"file_ids": []string{"other"}})
	put(t, b, owner, "/files/other", map[string]any{"id": "other", "document_text": "keep"})
	put(t, b, other, "/files/file-00", map[string]any{"id": "file-00", "document_text": "keep"})
	for range 2 {
		if _, err := store.Delete(t.Context(), call, "s1"); err != nil {
			t.Fatal(err)
		}
	}
	for _, id := range ids {
		if b.Exists(t, "users/"+owner+"/files/"+id) {
			t.Fatalf("attachment %s survived", id)
		}
	}
	if b.Exists(t, "users/"+owner+"/chat_sessions/s1") || b.Exists(t, "users/"+owner+"/messages/target") ||
		!b.Exists(t, "users/"+owner+"/chat_sessions/s2") || !b.Exists(t, "users/"+other+"/files/file-00") || get(t, b, "/files/other")["document_text"] != "keep" {
		t.Fatal("delete escaped its session or left a message")
	}
}

func TestDeleteSessionProviderCleanup(t *testing.T) {
	t.Parallel()
	b, store, call, _ := fixture(t, nil)
	ids := []string{"a", "b", "c", "d"}
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"file_ids": ids})
	for _, id := range ids {
		put(t, b, owner, "/files/"+id, map[string]any{"id": id, "openai_file_id": id, "document_text": "private",
			"video": map[string]any{"strip_file_id": id + "-strip", "transcript": "private", "duration_seconds": 12}})
	}
	var calls []string
	store.DeleteProviderFile = func(_ context.Context, id string) int {
		calls = append(calls, id)
		if id == "a" {
			if links, ok := get(t, b, "/chat_sessions/s1")["file_ids"].([]any); !ok || len(links) != 0 {
				t.Error("provider called before unlink")
			}
			if _, exists := get(t, b, "/files/a")["document_text"]; exists {
				t.Error("provider called before text removal")
			}
		}
		switch id {
		case "a-strip":
			return http.StatusForbidden
		case "b-strip":
			return http.StatusNotFound
		case "c":
			return http.StatusServiceUnavailable
		default:
			return http.StatusOK
		}
	}
	if _, err := store.Delete(t.Context(), call, "s1"); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(calls, []string{"a", "a-strip", "b", "b-strip", "c"}) || b.Exists(t, "users/"+owner+"/files/b") {
		t.Fatalf("unexpected provider cleanup %v", calls)
	}
	for _, id := range []string{"a", "c", "d"} {
		row := get(t, b, "/files/"+id)
		video, ok := row["video"].(map[string]any)
		if !ok || video["strip_file_id"] != id+"-strip" || video["duration_seconds"] != int64(12) || row["openai_file_id"] != id {
			t.Fatal("lost provider record")
		}
		if _, exists := row["document_text"]; exists {
			t.Error("document text survived")
		}
		if _, exists := video["transcript"]; exists {
			t.Error("video transcript survived")
		}
	}
}

func TestDeleteSessionAttachmentFences(t *testing.T) {
	t.Parallel()
	b, store, call, _ := fixture(t, nil)
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"file_ids": []string{"f"}})
	put(t, b, owner, "/files/f", map[string]any{"id": "f", "openai_file_id": "provider", "document_text": "held"})
	store.DeleteProviderFile = func(context.Context, string) int {
		t.Error("provider called despite hold or deletion marker")
		return http.StatusOK
	}
	hold := b.Raw.Doc("legal_holds/" + owner)
	if _, err := hold.Set(t.Context(), map[string]any{"active": false}); err != nil {
		t.Fatal(err)
	}
	if _, err := store.Delete(t.Context(), call, "s1"); err == nil || !b.Exists(t, "users/"+owner+"/chat_sessions/s1") {
		t.Fatal("malformed hold did not block deletion")
	}
	if _, err := hold.Set(t.Context(), map[string]any{"active": true, "issuer": "admin", "schema_version": "legal_hold.v1"}); err != nil {
		t.Fatal(err)
	}
	if _, err := store.Delete(t.Context(), call, "s1"); err != nil || b.Exists(t, "users/"+owner+"/chat_sessions/s1") || get(t, b, "/files/f")["document_text"] != "held" {
		t.Fatalf("hold failed to preserve attachment while removing chat: %v", err)
	}
	if _, err := hold.Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	put(t, b, owner, "/chat_sessions/s2", map[string]any{"file_ids": []string{"f"}})
	b.Mark(t, owner, map[string]any{"wipe_status": "running"})
	if _, err := store.Delete(t.Context(), call, "s2"); !errors.Is(err, docstore.ErrOwnerDeleting) || get(t, b, "/files/f")["document_text"] != "held" {
		t.Fatalf("account deletion fence: %v", err)
	}
}

func TestDeleteSessionRetainsProviderRecordWithoutClient(t *testing.T) {
	t.Parallel()
	b, store, call, _ := fixture(t, nil)
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"file_ids": []string{"pending"}})
	put(t, b, owner, "/files/pending", map[string]any{"id": "pending", "document_text": "private", "openai_file_id": "remote"})
	if _, err := store.Delete(t.Context(), call, "s1"); err != nil {
		t.Fatal(err)
	}
	row := get(t, b, "/files/pending")
	if _, exists := row["document_text"]; exists || row["openai_file_id"] != "remote" || b.Exists(t, "users/"+owner+"/chat_sessions/s1") {
		t.Fatal("without a provider client, only the scrubbed file record should remain")
	}
}

func TestDeleteSessionRechecksFenceAfterProvider(t *testing.T) {
	t.Parallel()
	b, store, call, _ := fixture(t, nil)
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"file_ids": []string{"pending"}})
	put(t, b, owner, "/files/pending", map[string]any{"id": "pending", "openai_file_id": "remote"})
	store.DeleteProviderFile = func(context.Context, string) int {
		b.Mark(t, owner, map[string]any{"wipe_status": "running"})
		return http.StatusOK
	}
	if _, err := store.Delete(t.Context(), call, "s1"); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("post-provider fence = %v", err)
	}
	if !b.Exists(t, "users/"+owner+"/files/pending") || !b.Exists(t, "users/"+owner+"/chat_sessions/s1") {
		t.Fatal("cascade continued after account wipe started")
	}
}

func TestDeleteSessionPreservesSharedAttachment(t *testing.T) {
	t.Parallel()
	b, store, call, _ := fixture(t, nil)
	put(t, b, owner, "/chat_sessions/s1", map[string]any{"file_ids": []string{"shared", "shared-provider", "solo"}})
	put(t, b, owner, "/chat_sessions/s2", map[string]any{"file_ids": []string{"shared", "shared-provider"}})
	put(t, b, owner, "/files/shared", map[string]any{"id": "shared", "document_text": "keep-text"})
	put(t, b, owner, "/files/shared-provider", map[string]any{"id": "shared-provider", "openai_file_id": "remote-shared", "document_text": "keep-provider-text",
		"video": map[string]any{"strip_file_id": "strip-shared", "transcript": "keep-transcript"}})
	put(t, b, owner, "/files/solo", map[string]any{"id": "solo", "document_text": "delete-me"})
	var providerCalls []string
	store.DeleteProviderFile = func(_ context.Context, id string) int {
		providerCalls = append(providerCalls, id)
		return http.StatusOK
	}
	if _, err := store.Delete(t.Context(), call, "s1"); err != nil {
		t.Fatal(err)
	}
	if b.Exists(t, "users/"+owner+"/chat_sessions/s1") || b.Exists(t, "users/"+owner+"/files/solo") {
		t.Fatal("s1 or solo attachment survived")
	}
	if len(providerCalls) != 0 {
		t.Fatalf("shared provider file deleted: %v", providerCalls)
	}
	if row := get(t, b, "/files/shared"); row["document_text"] != "keep-text" {
		t.Fatalf("shared file damaged: %v", row)
	}
	row := get(t, b, "/files/shared-provider")
	video, ok := row["video"].(map[string]any)
	if !ok || row["document_text"] != "keep-provider-text" || video["transcript"] != "keep-transcript" {
		t.Fatalf("shared provider file damaged: %v", row)
	}
}

func TestDeleteSessionPreservesSharedAttachmentAcrossPages(t *testing.T) {
	t.Parallel()
	b, store, call, _ := fixture(t, nil)
	put(t, b, owner, "/chat_sessions/s-del", map[string]any{"file_ids": []string{"shared-a", "shared-b", "solo"}})
	for i := range 100 {
		put(t, b, owner, fmt.Sprintf("/chat_sessions/a-%03d", i), map[string]any{"file_ids": []string{"shared-a"}})
	}
	put(t, b, owner, "/chat_sessions/z-late", map[string]any{"file_ids": []string{"shared-b"}})
	for _, id := range []string{"shared-a", "shared-b", "solo"} {
		put(t, b, owner, "/files/"+id, map[string]any{"id": id, "document_text": "text-" + id})
	}
	if _, err := store.Delete(t.Context(), call, "s-del"); err != nil {
		t.Fatal(err)
	}
	if b.Exists(t, "users/"+owner+"/chat_sessions/s-del") || b.Exists(t, "users/"+owner+"/files/solo") {
		t.Fatal("deleted session or solo attachment survived")
	}
	for _, id := range []string{"shared-a", "shared-b"} {
		if row := get(t, b, "/files/"+id); row["document_text"] != "text-"+id {
			t.Fatalf("shared file %s damaged across pages: %v", id, row)
		}
	}
}
