package sessionprivacy

import (
	"testing"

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
