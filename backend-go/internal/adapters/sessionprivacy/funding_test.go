package sessionprivacy

import (
	"testing"
	"time"
)

// TestRefusalFenceMetersNothing keeps a revoked grant's paid mark on the chunk
// without charging it to owner_usage: only a completed chunk counts.
func TestRefusalFenceMetersNothing(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	if _, err := s.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('owner');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s1',NULL,1,20);
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,object_uri,
			object_generation,reservation,reserved_at,authorized_at,lease_until,metadata)
			VALUES ('owner','byok','s1',1,2,'reserved','gs://fixture/byok',1,'1',statement_timestamp(),
				statement_timestamp(),statement_timestamp()+interval '1 minute','{"funding":"byok"}'),
			       ('owner','platform','s1',3,4,'reserved','gs://fixture/platform',1,'2',statement_timestamp(),
				statement_timestamp(),statement_timestamp()+interval '1 minute','{}');
	`); err != nil {
		t.Fatal(err)
	}
	if err := s.Apply(ctx, Notice{UID: "owner", Revision: time.Date(2026, 12, 9, 0, 0, 0, 0, time.UTC), Refused: true}); err != nil {
		t.Fatal(err)
	}
	var paidChunks, paidCalls int
	if err := s.pool.QueryRow(ctx, `SELECT (SELECT count(*) FROM session_chunks WHERE uid='owner' AND paid AND state='failed'),
		(SELECT COALESCE(sum(paid_calls),0) FROM owner_usage WHERE uid='owner')`).Scan(&paidChunks, &paidCalls); err != nil {
		t.Fatal(err)
	}
	if paidChunks != 2 || paidCalls != 0 {
		t.Fatalf("fenced paid chunks = %d, metered calls = %d; want 2 and 0", paidChunks, paidCalls)
	}
}
