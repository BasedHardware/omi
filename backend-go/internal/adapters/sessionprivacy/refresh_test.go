package sessionprivacy

import (
	"crypto/sha256"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestRefreshSelectsOnlyInflightOwners(t *testing.T) {
	s := openTestStore(t)
	docs := docstoretest.Open(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('active'),('idle'),('other'),('deleting'),('legacy');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
			VALUES ('active','s1',NULL,1,2),('active','s2',NULL,10,11),
			       ('idle','s3','conv',1,2),('other','s4',NULL,1,2),('deleting','s5',NULL,1,2),
			       ('legacy','s6','published',1,2);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,object_uri,object_generation)
			VALUES ('active','chunk','s1',1,2,'pending','gs://fixture/staged',1);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,object_uri,
			object_generation,reservation,reserved_at,authorized_at,lease_until)
			VALUES ('legacy','paid','s6',1,2,'reserved','gs://fixture/paid',1,'1',
				statement_timestamp(),statement_timestamp(),statement_timestamp()+interval '1 minute');
	`); err != nil {
		t.Fatal(err)
	}
	now := time.Date(2026, 12, 4, 0, 0, 0, 0, time.UTC)
	for _, uid := range []string{"active", "legacy"} {
		if err := s.Apply(ctx, Notice{UID: uid, Revision: now, Refused: true}); err != nil {
			t.Fatal(err)
		}
	}
	var deferred time.Time
	if err := s.pool.QueryRow(ctx, `SELECT staging_purge_if_refused_at FROM session_chunks
		WHERE uid='legacy' AND state='failed' AND staging_purge_at IS NULL`).Scan(&deferred); err != nil {
		t.Fatalf("legacy refusal should fence without scheduling cleanup: %v", err)
	}
	for _, uid := range []string{"active", "idle", "deleting", "legacy"} {
		key := fmt.Sprintf("%x", sha256.Sum256([]byte(uid)))
		_, err := docs.Raw.Collection(privacyCollection).Doc(key).Set(ctx, map[string]any{
			"go_revision": now, "go_owner_key": key, "go_user_refused": true, "go_deleting": uid == "deleting",
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	if err := s.Refresh(ctx, docs.Store); err != nil {
		t.Fatal(err)
	}
	for uid, want := range map[string]bool{"active": true, "idle": false, "other": false, "deleting": true} {
		got, err := s.PublicationRefused(ctx, uid, "s1")
		if err != nil || got != want {
			t.Errorf("refused(%s) = %t, %v, want %t", uid, got, err, want)
		}
	}
	targets, err := s.PublicationTargets(ctx, now, 1)
	if err != nil || len(targets) != 1 || targets[0].UID != "other" {
		t.Fatalf("eligible targets = %+v, %v", targets, err)
	}
	var pending int
	err = s.pool.QueryRow(ctx, "SELECT count(*) FROM session_privacy_purges WHERE uid='deleting' AND conversation_id=''").Scan(&pending)
	if err != nil || pending != 1 {
		t.Fatalf("backstop deletion duties = %d, %v", pending, err)
	}
	err = s.pool.QueryRow(ctx, `SELECT count(*) FROM session_chunks
		WHERE uid='active' AND state='failed' AND staging_purge_at IS NOT NULL`).Scan(&pending)
	if err != nil || pending != 1 {
		t.Fatalf("same-revision backstop staging duties = %d, %v", pending, err)
	}
	var due time.Time
	var paidCalls int
	err = s.pool.QueryRow(ctx, `SELECT c.staging_purge_at,u.paid_calls
		FROM session_chunks c JOIN owner_usage u USING (uid)
		WHERE c.uid='legacy' AND c.state='failed' AND c.staging_purge_if_refused_at IS NULL`).Scan(&due, &paidCalls)
	if err != nil || !due.Equal(deferred) || paidCalls != 1 {
		t.Fatalf("refreshed cleanup = %v, want %v, paid calls = %d, err = %v", due, deferred, paidCalls, err)
	}
}

func TestPublicationTargetsIncludesFinishedDrainedSessionWithoutDebounce(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	now := time.Now().UTC()
	if _, err := s.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('u')`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,dirty_since,last_result_at,revision,flushed,kind,finish)
			VALUES
				('u','finished-drained','c1',1,2,$1,$1,1,0,'native_record','{"job_id":"j","revision":1,"upload_revision":1,"sealed_at":1}'::jsonb),
				('u','finished-active','c2',3,4,$1,$1,1,0,'native_record','{"job_id":"j","revision":1,"upload_revision":1,"sealed_at":1}'::jsonb),
				('u','unfinished','c3',5,6,$1,$1,1,0,'external_upload',NULL)
	`, now); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,object_uri,object_generation)
			VALUES ('u','k-active','finished-active',3,4,'pending','gs://fixture/a',1)
	`); err != nil {
		t.Fatal(err)
	}
	targets, err := s.PublicationTargets(ctx, now, 10)
	if err != nil || len(targets) != 1 || targets[0].ID != "finished-drained" {
		t.Fatalf("targets = %+v, %v; want only finished-drained", targets, err)
	}
}
