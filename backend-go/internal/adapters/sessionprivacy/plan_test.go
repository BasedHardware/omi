package sessionprivacy

import (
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
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,route,state)
 SELECT uid,'session','chunk',1,2,'gpu',CASE WHEN uid::int<=100 THEN 'pending' ELSE 'complete' END FROM queue_tenants;
 INSERT INTO session_privacy_purges(uid,conversation_id,retry_at) SELECT uid,'other',now()+interval '1 day' FROM queue_tenants;
 ANALYZE queue_tenants; ANALYZE sessions; ANALYZE session_chunks; ANALYZE session_privacy_purges;`)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	pgtest.CheckPlan(t, s.pool, "page", publicationPageSQL, now, "", "", time.Time{}, now)
	pgtest.CheckPlan(t, s.pool, "purge", purgeDueSQL)
	pgtest.CheckPlan(t, s.pool, "refresh", refreshOwnersSQL)
}
