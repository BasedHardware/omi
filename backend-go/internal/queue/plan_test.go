package queue

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pgtest"
)

func TestQueuePollPlan(t *testing.T) {
	ctx, s := testStore(t)
	_, err := s.pool.Exec(ctx, `
 INSERT INTO queue_tenants(uid) SELECT n FROM generate_series(1,12000) n;
 INSERT INTO queue_lanes(uid,kind,order_key) SELECT uid,'demo','lane' FROM queue_tenants;
 INSERT INTO queue_jobs(job_key,uid,kind,format,subject,meta,order_key,order_at,order_sub_us,order_sort,lane_head,state,step,ready_at,run_at,outcome)
 SELECT uid||'-'||i,uid,'demo',1,uid,'{}',CASE WHEN i=1 THEN 'lane' END,now(),0,'',i=1 AND uid::int%2=0,
 CASE WHEN i>2 THEN 'completed' ELSE 'ready' END,'start',CASE WHEN i<=2 THEN now() END,now(),CASE WHEN i>2 THEN 'success' END
 FROM queue_tenants CROSS JOIN generate_series(1,4) i;
 ANALYZE queue_jobs; ANALYZE queue_lanes; ANALYZE queue_tenants;`)
	if err != nil {
		t.Fatal(err)
	}
	can := everything(s)
	pgtest.CheckPlan(t, s.pool, "candidate", candidate, can.kinds, can.formats)
	pgtest.CheckPlan(t, s.pool, "noAudioFits", externalCandidate, can.kinds, can.formats, 30.0)
	pgtest.CheckPlan(t, s.pool, "direct", direct, "1-1")
	pgtest.CheckPlan(t, s.pool, "cascade", "DELETE FROM queue_jobs WHERE uid=$1", "1")
	// A mostly future queue must seek to the statement time boundary.
	if _, err := s.pool.Exec(ctx, `UPDATE queue_jobs SET ready_at=now()+interval '1 day'
		WHERE ready_at IS NOT NULL; ANALYZE queue_jobs`); err != nil {
		t.Fatal(err)
	}
	pgtest.CheckPlan(t, s.pool, "nextDue", nextDueSQL, can.kinds)
	pgtest.CheckPlan(t, s.pool, "stranded", strandedSQL, can.kinds, can.formats)
}
