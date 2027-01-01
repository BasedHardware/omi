package docstore

import (
	"slices"
	"testing"
)

// ConversationAuthorityForTest also drives the emulator commit checks.
var ConversationAuthorityForTest = []string{
	"capture_time_trust",
	"data_protection_level",
	"deleted",
	"deleted_spans",
	"home_hidden_reason",
	"is_deleted",
	"is_locked",
	"owner_uid",
	"pre_pairing_quarantined",
	"private_cloud_sync_enabled",
	"record_lane_owner",
	"send_blocked_spans",
	"sync_merged_into",
	"uses_custom_stt",
	"v3_audio_erased",
	"v3_audio_purge_pending",
	"v3_claims_transferred_to",
	"v3_owner_deleted",
	"v3_recording_text_erased",
	"v3_text_erased",
}

func TestConversationAuthorityMask(t *testing.T) {
	t.Parallel()
	if !slices.Equal(conversationAuthorityFields(), ConversationAuthorityForTest) {
		t.Fatalf("conversation authority fields = %v", conversationAuthorityFields())
	}
	ref, err := Doc("users", "owner", "conversations", "conversation")
	if err != nil {
		t.Fatal(err)
	}
	for _, field := range ConversationAuthorityForTest {
		for _, path := range []string{field, field + ".child", "`" + field + "`", "`" + field + "`.child"} {
			if privacyTokenPath(ref, false, map[string]any{path: true}) != ownerPrivacyTokenPath("owner") {
				t.Errorf("missed %s", path)
			}
		}
	}
}

func TestExplicitAndAuthorityRotationsShareOneCommitWrite(t *testing.T) {
	t.Parallel()
	const owner = "fixture-owner"
	conversation, err := Doc("users", owner, "conversations", "fixture-conversation")
	if err != nil {
		t.Fatal(err)
	}
	for _, fields := range []map[string]any{
		{"title": "metadata only"},
		{"private_cloud_sync_enabled": false},
	} {
		var tx Tx
		if err := tx.notePrivacyWrite(conversation, false, true, fields); err != nil {
			t.Fatal(err)
		}
		for range 2 {
			if err := tx.RotateBatchPrivacyToken(owner); err != nil {
				t.Fatal(err)
			}
		}
		if _, ownerScheduled := tx.privacyPaths[ownerPrivacyTokenPath(owner)]; !ownerScheduled || len(tx.privacyPaths) != 1 {
			t.Fatalf("want one masked write for the owner, got %v", tx.privacyPaths)
		}
	}
}
