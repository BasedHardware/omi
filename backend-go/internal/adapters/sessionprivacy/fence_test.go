package sessionprivacy

import (
	"crypto/sha256"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestPublicationRechecksExplicitPurgeTarget(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,target_conversation_id,capture_start_s,capture_end_s)
		VALUES ('owner','local','target',1,2),('owner','keep','other',3,4)`); err != nil {
		t.Fatal(err)
	}
	if err := s.EnqueueConversation(ctx, "owner", "target"); err != nil {
		t.Fatal(err)
	}
	for range 2 {
		for id, want := range map[string]bool{"local": true, "keep": false} {
			got, err := s.PublicationRefused(ctx, "owner", id)
			if err != nil || got != want {
				t.Fatalf("refused(%s) = %t, %v, want %t", id, got, err, want)
			}
		}
	}
}

func TestMalformedProjectionCannotReleaseDeletion(t *testing.T) {
	s := openTestStore(t)
	docs := docstoretest.Open(t)
	ctx := t.Context()
	now := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	if err := s.Apply(ctx, Notice{UID: "owner", Revision: now, Refused: true, Deleting: true}); err != nil {
		t.Fatal(err)
	}
	key := fmt.Sprintf("%x", sha256.Sum256([]byte("owner")))
	_, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(ctx, map[string]any{
		"go_owner_key": key, "go_revision": now.Add(time.Second), "go_deleting": "true",
	})
	if err != nil {
		t.Fatal(err)
	}
	if err = s.refreshOwner(ctx, docs.Store, "owner"); err == nil {
		t.Error("accepted a non-boolean deletion flag")
	}
	var pending bool
	err = s.pool.QueryRow(ctx, `SELECT EXISTS (SELECT FROM session_privacy_purges
		WHERE uid='owner' AND conversation_id='' AND finished_at IS NULL)`).Scan(&pending)
	if err != nil || !pending {
		t.Fatalf("lost deletion duty: pending=%t, err=%v", pending, err)
	}
}

// TestRefusalErasesUnpublishedVendorText applies each refusal kind after a
// vendor receipt was saved. The refused owner keeps no transcript text on a
// chunk that can no longer be published, and E2EE or sync-off also erase
// settled text the session never flushed. Published chunks and other owners
// are untouched.
func TestRefusalErasesUnpublishedVendorText(t *testing.T) {
	for name, notice := range map[string]Notice{
		"e2ee or sync off": {Refused: true, PurgeStaging: true},
		"deletion grace":   {Refused: true, Deleting: true},
		"legacy refusal":   {Refused: true},
	} {
		policy := notice.PurgeStaging
		t.Run(name, func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			if _, err := s.pool.Exec(ctx, `
				INSERT INTO queue_tenants(uid) VALUES ('owner'),('other');
				INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES ('owner','s1',1,20),('other','s1',1,20);
				-- s2 was flushed at revision 1, then a later chunk dirtied it again.
				INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed,dirty_since)
				VALUES ('owner','s2',1,20,2,1,statement_timestamp()-interval '1 minute'),
				       ('other','s2',1,20,2,1,statement_timestamp()-interval '1 minute');
				INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,object_uri,
					object_generation,reservation,reserved_at,authorized_at,lease_until,result,paid)
				VALUES ('owner','receipt','s1',1,2,'reserved','soniox','gs://fixture/r',1,'1',statement_timestamp(),
					statement_timestamp(),statement_timestamp()+interval '1 minute','{"text":"secret"}',true),
				       ('owner','fenced','s1',3,4,'failed','soniox',NULL,NULL,'2',statement_timestamp(),
					statement_timestamp(),NULL,'{"text":"secret"}',true),
				       ('owner','published','s1',5,6,'complete','soniox',NULL,NULL,'3',statement_timestamp(),
					statement_timestamp(),NULL,'{"text":"kept"}',true),
				       ('other','fenced','s1',3,4,'failed','soniox',NULL,NULL,'4',statement_timestamp(),
					statement_timestamp(),NULL,'{"text":"other"}',true);
				INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route,
					reservation,reserved_at,authorized_at,result,paid,settled_at,result_revision)
				VALUES ('owner','flushed','s2',1,2,'complete','soniox','5',statement_timestamp(),statement_timestamp(),
					'{"text":"kept"}',true,statement_timestamp()-interval '2 minutes',1),
				       ('owner','unflushed','s2',3,4,'complete','soniox','6',statement_timestamp(),statement_timestamp(),
					'{"text":"secret"}',true,statement_timestamp()-interval '61 seconds',2),
				       ('other','unflushed','s2',3,4,'complete','soniox','7',statement_timestamp(),statement_timestamp(),
					'{"text":"other"}',true,statement_timestamp(),2)`); err != nil {
				t.Fatal(err)
			}
			notice.UID, notice.Revision = "owner", time.Date(2026, 12, 13, 0, 0, 0, 0, time.UTC)
			if err := s.Apply(ctx, notice); err != nil {
				t.Fatal(err)
			}
			rows, err := s.pool.Query(ctx, `SELECT uid||'/'||chunk_key,state,result IS NOT NULL FROM session_chunks ORDER BY 1`)
			if err != nil {
				t.Fatal(err)
			}
			got := map[string]bool{}
			for rows.Next() {
				var key, state string
				var text bool
				if err := rows.Scan(&key, &state, &text); err != nil {
					t.Fatal(err)
				}
				if key == "owner/receipt" && state != "failed" {
					t.Errorf("receipt state %q, want failed", state)
				}
				got[key] = text
			}
			if err := rows.Err(); err != nil {
				t.Fatal(err)
			}
			// E2EE and sync-off also erase settled text the session never
			// flushed. A deletion grace keeps it for a restore.
			want := map[string]bool{"owner/receipt": false, "owner/fenced": false, "owner/published": true,
				"owner/flushed": true, "owner/unflushed": !policy, "other/fenced": true, "other/unflushed": true}
			for key, text := range want {
				if got[key] != text {
					t.Errorf("%s keeps text = %t, want %t", key, got[key], text)
				}
			}
		})
	}
}
