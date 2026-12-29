package batchconv

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A new conversation carries its account's cloud sync setting, read in the same transaction. Off refuses
// new uploads at intake, so only words of audio accepted before it get here.
func TestANewConversationCarriesItsAccountsCloudSyncSetting(t *testing.T) {
	for name, tc := range map[string]struct {
		owner         map[string]any
		created, sync bool
	}{
		"on":                 {owner: map[string]any{"private_cloud_sync_enabled": true}, created: true, sync: true},
		"never set":          {owner: map[string]any{"language": "en"}, created: true, sync: true},
		"off":                {owner: map[string]any{"private_cloud_sync_enabled": false}, created: true},
		"unreadable setting": {owner: map[string]any{"private_cloud_sync_enabled": "yes"}, created: true},
		"migrating":          {owner: map[string]any{"private_cloud_sync_enabled": true, "migration_status": "running"}},
		"end to end":         {owner: map[string]any{"private_cloud_sync_enabled": true, "data_protection_level": "e2ee"}},
		"no account":         {},
	} {
		t.Run(name, func(t *testing.T) {
			db, ctx := docstoretest.Open(t), t.Context()
			user := db.Raw.Collection("users").Doc(testSessionOwner)
			if tc.owner != nil {
				if _, err := user.Set(ctx, tc.owner); err != nil {
					t.Fatal(err)
				}
			}
			writer := testSessionWriter(t, db, map[string]int{})
			row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
			_, err := writer.Initialize(ctx, queuetest.Admitting(t, testSessionOwner), row)
			if created := err == nil; created != tc.created {
				t.Fatalf("initialize = %v", err)
			}
			rows, err := user.Collection("conversations").Documents(ctx).GetAll()
			if err != nil {
				t.Fatal(err)
			}
			if !tc.created {
				if len(rows) != 0 {
					t.Fatalf("a refused owner got %d conversations", len(rows))
				}
				return
			}
			if len(rows) != 1 || rows[0].Data()["private_cloud_sync_enabled"] != tc.sync {
				t.Fatalf("created %d conversations, want one with cloud sync %v", len(rows), tc.sync)
			}
		})
	}
}

func TestDeletedConversationGetsNoTextThoughItsFlagSaysCloudSyncIsOn(t *testing.T) {
	db, ctx := docstoretest.Open(t), t.Context()
	user := db.Raw.Collection("users").Doc(testSessionOwner)
	if _, err := user.Set(ctx, map[string]any{"private_cloud_sync_enabled": true}); err != nil {
		t.Fatal(err)
	}
	writer, a := testSessionWriter(t, db, map[string]int{}), queuetest.Admitting(t, testSessionOwner)
	row := session.Session{UID: testSessionOwner, ID: "session", CaptureStart: 100, CaptureEnd: 101, Revision: 1}
	target, err := writer.Initialize(ctx, a, row)
	if err != nil {
		t.Fatal(err)
	}
	row.ConversationID, row.Protection, row.ConversationVersion = target.ID, target.Protection, target.Version
	ref := user.Collection("conversations").Doc(target.ID)
	doc, err := ref.Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	fields := doc.Data()
	fields["deleted"] = true
	if _, err = ref.Set(ctx, fields); err != nil {
		t.Fatal(err)
	}
	if err = writer.Flush(ctx, a, row, []session.Chunk{sessionResult(row, 100, "speech")}); err == nil {
		t.Fatal("a deleted conversation accepted text")
	}
	if doc, err = ref.Get(ctx); err != nil {
		t.Fatal(err)
	}
	if doc.Data()["has_content"] != false {
		t.Fatal("text was written")
	}
}
