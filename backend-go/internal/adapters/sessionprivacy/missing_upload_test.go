package sessionprivacy

import (
	"context"
	"slices"
	"strings"
	"testing"
)

// A provisional session spans a second range. A targetless part between the two
// ranges must stay in staging until the owner confirms deletion. Its manifest
// also names an expired silent piece of the old upload. Neither receipt can
// be cancelled by that piece expiring.
func TestMissingWaitPreservesUncommittedUpload(t *testing.T) {
	for _, notice := range []bool{false, true} {
		name := "marker"
		if notice {
			name = "notice"
		}
		t.Run(name, func(t *testing.T) {
			s := openTestStore(t)
			ctx := t.Context()
			if _, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('owner');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,deleted_at) VALUES ('owner','bound','conv',1000,1100,now());
 INSERT INTO sessions(uid,session_id,target_conversation_id,capture_start_s,capture_end_s,kind) VALUES ('owner','provisional','conv',9000,9100,'external_upload');
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,result,object_uri,object_generation) VALUES ('owner',repeat('a',64),'bound',1000,1100,'complete','{"text":"x"}','gs://f/a',1);
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,upload_ids,object_uri,object_generation)
 VALUES ('owner',repeat('0',64),'bound',1000,1100,'complete',ARRAY['old'],'gs://f/0',1);
 INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,committed)
 VALUES ('owner',repeat('e',64),2,'old',ARRAY[repeat('0',64)],true);
 INSERT INTO session_privacy_purges(uid,conversation_id,inferred,wait_reason,enqueued_at,capture_start_s,capture_end_s)
 VALUES ('owner','conv',true,'missing',now()-interval '8 days',1000,1100)
 ON CONFLICT (uid,conversation_id) DO UPDATE SET inferred=true,wait_reason='missing',enqueued_at=now()-interval '8 days',capture_start_s=1000,capture_end_s=1100;
 INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys) VALUES ('owner',repeat('b',64),3,'h',ARRAY[repeat('c',64),repeat('0',64)]);
 INSERT INTO session_external_parts(uid,content_id,epoch,chunk_key,payload) VALUES ('owner',repeat('b',64),3,repeat('c',64),
  '{"capture_start":5000,"capture_end":5100,"metadata":{}}');`); err != nil {
				t.Fatal(err)
			}
			verdict := VerdictMissing
			var removed []string
			e := Eraser{
				Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
					return false, func(context.Context) error { return nil }, nil
				},
				Verify:  func(context.Context, string, string) (Verdict, error) { return verdict, nil },
				Remove:  func(_ context.Context, _, k string) error { removed = append(removed, k); return nil },
				Expired: func(_ context.Context, _, key string) (bool, error) { return key != strings.Repeat("a", 64), nil },
			}

			if err := s.PurgeDue(ctx, e); err != nil {
				t.Fatal(err)
			}
			var parts, cancelled, fenced, expired int
			if err := s.pool.QueryRow(ctx, `SELECT (SELECT count(*) FROM session_external_parts),
		(SELECT count(*) FROM session_external_receipts WHERE cancelled),
		(SELECT count(*) FROM session_privacy_purges WHERE conversation_id='conv' AND (fenced_at IS NOT NULL OR capture_end_s>1100)),
		(SELECT count(*) FROM session_chunks WHERE chunk_key=repeat('0',64))`).Scan(&parts, &cancelled, &fenced, &expired); err != nil {
				t.Fatal(err)
			}
			if len(removed) != 0 || parts != 1 || cancelled != 0 || fenced != 0 || expired != 0 {
				t.Fatalf("missing card changed fresh staging: removed=%v parts=%d cancelled=%d fenced=%d expired=%d", removed, parts, cancelled, fenced, expired)
			}
			if notice {
				if err := s.EnqueueConversation(ctx, "owner", "conv"); err != nil {
					t.Fatal(err)
				}
			} else {
				verdict = VerdictDeleted
				if _, err := s.pool.Exec(ctx, "UPDATE session_privacy_purges SET retry_at=now()"); err != nil {
					t.Fatal(err)
				}
			}
			if err := s.PurgeDue(ctx, e); err != nil {
				t.Fatal(err)
			}
			if err := s.pool.QueryRow(ctx, "SELECT count(*) FROM session_external_parts").Scan(&parts); err != nil {
				t.Fatal(err)
			}
			if parts != 0 || !slices.Contains(removed, strings.Repeat("c", 64)) {
				t.Fatalf("confirmed deletion left staged part: parts=%d removed=%v", parts, removed)
			}
		})
	}
}
