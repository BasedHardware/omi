package sessionprivacy

import (
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func TestExternalStagingPlan(t *testing.T) {
	s := openTestStore(t)
	_, err := s.pool.Exec(t.Context(), `
 INSERT INTO queue_tenants(uid) SELECT n FROM generate_series(1,12000) n;
 INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys,cancelled)
 SELECT uid,lpad(uid,64,'0'),1,uid,ARRAY['a','b'],uid::int%100=0 FROM queue_tenants;
 INSERT INTO session_external_parts(uid,content_id,epoch,chunk_key,created_at,payload)
 SELECT uid,content_id,epoch,k,now()-uid::int*interval '1 second','{}'
 FROM session_external_receipts CROSS JOIN LATERAL unnest(keys) k;
 ANALYZE session_external_receipts; ANALYZE session_external_parts;`)
	if err != nil {
		t.Fatal(err)
	}
	pgtest.CheckPlan(t, s.pool, "external", externalStagingSQL)
}

func TestPrivacyPollPlans(t *testing.T) {
	s := openTestStore(t)
	_, err := s.pool.Exec(t.Context(), `
 INSERT INTO queue_tenants(uid) SELECT n FROM generate_series(1,30000) n;
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at,conversation_id,revision,flushed,summary_at)
 SELECT uid,'session',1,2,now(),CASE WHEN uid::int>100 THEN 'published' END,1,1,
 CASE WHEN uid::int>100 THEN now() END FROM queue_tenants;
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,route,state,object_uri,object_generation)
 SELECT uid,'session','chunk',1,2,'gpu',CASE WHEN uid::int<=100 THEN 'pending' ELSE 'complete' END,'gs://fixture/kept',1 FROM queue_tenants;
 INSERT INTO session_privacy_purges(uid,conversation_id,retry_at) SELECT uid,'other',now()+interval '1 day' FROM queue_tenants;
 ANALYZE queue_tenants; ANALYZE sessions; ANALYZE session_chunks; ANALYZE session_privacy_purges;`)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	pgtest.CheckPlan(t, s.pool, "page", publicationPageSQL, PublicationCursor{}.args(now)...)
	pgtest.CheckPlan(t, s.pool, "purge", purgeDueSQL)
	pgtest.CheckPlan(t, s.pool, "refresh", refreshOwnersSQL, int64(3), s.locked.From, s.locked.Until)
}

func TestPurgeChunksPlan(t *testing.T) {
	s := openTestStore(t)
	ctx := t.Context()
	_, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT n FROM generate_series(1,20000) n;
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s)
 SELECT uid,'s'||k,CASE WHEN k=1 THEN 'conv' END,k,k+1 FROM queue_tenants, generate_series(1,2) k;
 INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state)
 SELECT uid,'c'||k,'s'||k,k,k+1,'complete' FROM queue_tenants, generate_series(1,2) k;
 INSERT INTO session_chunks(uid,chunk_key,capture_start_s,capture_end_s,state,metadata)
 SELECT uid,'silent',1,2,'silent','{"conversation_id":"conv"}' FROM queue_tenants;
 ANALYZE queue_tenants; ANALYZE sessions; ANALYZE session_chunks;`)
	if err != nil {
		t.Fatal(err)
	}
	// The former statement, kept here to prove the rewrite pages the same keys.
	const former = `SELECT c.chunk_key FROM session_chunks c LEFT JOIN sessions s USING (uid,session_id)
        WHERE (s.` + matchesPurge + `) OR (c.uid=$1 AND c.session_id IS NULL AND c.state='silent'
            AND c.metadata->>'conversation_id'=$2) ORDER BY c.chunk_key LIMIT $3`
	for _, conversation := range []string{"conv", "s2", "none"} {
		for _, limit := range []int{1, 16} {
			var want, got []string
			if err := s.pool.QueryRow(ctx, "SELECT COALESCE(array_agg(chunk_key),'{}') FROM ("+former+") q", "7", conversation, limit).Scan(&want); err != nil {
				t.Fatal(err)
			}
			if err := s.pool.QueryRow(ctx, "SELECT COALESCE(array_agg(chunk_key),'{}') FROM ("+purgeChunksSQL+") q", "7", conversation, limit).Scan(&got); err != nil {
				t.Fatal(err)
			}
			if !slices.Equal(got, want) {
				t.Fatalf("%s/%d: got %v, want %v", conversation, limit, got, want)
			}
		}
	}
	pgtest.CheckPlan(t, s.pool, "chunks", purgeChunksSQL, "7", "conv", 16)
	pgtest.CheckPlan(t, s.pool, "expired", expiredChunksSQL, "7", "conv", 16)
	_, setupErr := s.pool.Exec(ctx, `
 UPDATE sessions SET target_conversation_id='conv' WHERE uid='7' AND session_id='s2';
 UPDATE session_chunks SET result='{"text":"fixture"}' WHERE uid IN ('7','8') AND session_id IS NOT NULL;
 INSERT INTO session_privacy_purges(uid,conversation_id,inferred,wait_reason,enqueued_at)
 VALUES ('7','conv',true,'missing',now()-interval '8 days')`)
	if setupErr != nil {
		t.Fatal(setupErr)
	}
	pgtest.CheckPlan(t, s.pool, "missingResults", "SELECT ("+missingResultsSQL+") FROM session_privacy_purges p")
	groups, readErr := s.Backlog(ctx)
	if readErr != nil || len(groups) != 1 || groups[0].MissingResults != 2 {
		t.Fatalf("expected bound and provisional results for this owner only, got %+v, %v", groups, readErr)
	}
}
