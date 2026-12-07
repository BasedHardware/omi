package docstore

import "testing"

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
