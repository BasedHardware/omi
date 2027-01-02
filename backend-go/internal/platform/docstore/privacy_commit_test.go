package docstore_test

import (
	"crypto/sha256"
	"fmt"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestConversationPrivacyCommits(t *testing.T) {
	t.Parallel()
	b := open(t)
	const owner = "fixture-owner"
	conv := ref(t, "users", owner, "conversations", "conversation")
	tomb := ref(t, "users", owner, "deleted_conversations", "conversation")
	token := b.Raw.Collection("batch_pipeline_privacy").Doc(fmt.Sprintf("%x", sha256.Sum256([]byte(owner))))
	var previous string
	check := func(label string, rotate bool, write func(*docstore.Tx) error) {
		t.Helper()
		if err := b.Store.Fenced(t.Context(), &alive{tenant: owner}, owner, write); err != nil {
			t.Fatalf("%s: %v", label, err)
		}
		snap, err := token.Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		next, ok := snap.Data()["memo_token"].(string)
		if !ok || len(next) != 32 || (next != previous) != rotate {
			t.Fatalf("%s: want rotation %t", label, rotate)
		}
		previous = next
	}
	metadata := map[string]any{"updated_at": 1}
	check("create", true, func(tx *docstore.Tx) error { return tx.Create(conv, metadata) })
	for _, field := range docstore.ConversationAuthorityForTest {
		check(field, true, func(tx *docstore.Tx) error { return tx.Update(conv, map[string]any{field + ".child": true}) })
		check(field+" merge", true, func(tx *docstore.Tx) error { return tx.Merge(conv, map[string]any{field: false}) })
	}
	for _, field := range []string{"claims", "transcript_segments", "structured", "updated_at", "home_display", "recording_pieces", "audio_files"} {
		check(field, false, func(tx *docstore.Tx) error { return tx.Update(conv, map[string]any{field: 2}) })
	}
	check("replace", true, func(tx *docstore.Tx) error { return tx.Set(conv, metadata) })
	check("delete", true, func(tx *docstore.Tx) error { return tx.Delete(conv) })
	check("upsert", true, func(tx *docstore.Tx) error { return tx.Merge(conv, metadata) })
	check("tombstone", true, func(tx *docstore.Tx) error { return tx.Set(tomb, metadata) })
	check("tombstone metadata", true, func(tx *docstore.Tx) error { return tx.Update(tomb, metadata) })
}
