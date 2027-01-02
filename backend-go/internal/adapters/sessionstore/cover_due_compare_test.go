package sessionstore

import (
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Reference page before the candidate index rewrite.
const oldCoverDueSQL = `WITH page AS (SELECT DISTINCT uid FROM sessions WHERE uid>$1 ORDER BY uid LIMIT $4),
 o AS MATERIALIZED (SELECT page.uid,(SELECT e.sealed_through FROM session_engine_seals e
  WHERE e.uid=page.uid AND ` + drainedSeal + `) AS drained FROM page)
 SELECT o.uid,(SELECT extract(epoch FROM min(` + dueSince + `))::float8 FROM session_chunks c JOIN sessions s USING(uid,session_id)
  WHERE c.uid=o.uid AND NOT ` + byokChunk + ` AND ` + accessibleSession + `
  AND NOT EXISTS (SELECT FROM session_privacy_purges p WHERE p.uid=c.uid AND p.conversation_id='' AND p.finished_at IS NULL)
  AND NOT EXISTS (SELECT FROM unnest(ARRAY[s.session_id,s.conversation_id,NULLIF(s.target_conversation_id,'')]) AS k(id)
   WHERE (SELECT true FROM session_privacy_purges p WHERE p.uid=c.uid AND p.conversation_id=k.id)
      OR (SELECT true FROM session_record_retention r WHERE r.uid=c.uid AND r.conversation_id=k.id AND r.blocked))
  AND ((` + pendingCover + ` AND c.allowance_deadline<=statement_timestamp()+interval '24 hours')
   OR (` + expiredHold + ` AND ` + coverCopy + ` AND (o.drained IS NULL OR ` + chunkEpoch + `>o.drained))))
 FROM o ORDER BY o.uid`

// Compare ordered rows including NULL oldest (owners that advance only the cursor).
// Both queries share statement_timestamp so copy and deadline fences agree.
func TestCoverDueMatchesOwnerScan(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	now := time.Now()
	s.locked = session.LockedUploads{From: now.AddDate(0, 0, -17), Until: now.AddDate(0, 0, -15)}
	ctx := t.Context()
	exec := func(sql string) {
		t.Helper()
		if _, err := s.pool.Exec(ctx, sql); err != nil {
			t.Fatal(err)
		}
	}
	exec(`SELECT setseed(0.42);
 INSERT INTO queue_tenants(uid) SELECT 'u'||lpad(i::text,3,'0') FROM generate_series(1,200) i;
 INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,deleted_at,conversation_id,target_conversation_id)
 SELECT uid,i,1,2,CASE WHEN random()<0.1 THEN now() END,'c'||i,'t'||i
 FROM queue_tenants CROSS JOIN generate_series(1,3) i;
 INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting)
 SELECT uid,now(),1,'',random()<0.5,false FROM queue_tenants WHERE random()<0.2;
 INSERT INTO session_privacy_purges(uid,conversation_id,finished_at)
 SELECT uid,'',CASE WHEN random()<0.5 THEN now() END FROM queue_tenants WHERE random()<0.1;
 INSERT INTO session_privacy_purges(uid,conversation_id)
 SELECT uid,conversation_id FROM sessions WHERE random()<0.15;
 INSERT INTO session_record_retention(uid,conversation_id,blocked)
 SELECT uid,target_conversation_id,random()<0.8 FROM sessions WHERE random()<0.2;
 INSERT INTO session_engine_seals SELECT uid,1 FROM queue_tenants WHERE random()<0.5;
 INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,received_at,
 object_uri,object_generation,allowance_deadline,settled_at,metadata)
 SELECT uid,session_id,session_id||'-'||i,1,2,
 (ARRAY['pending','failed','complete'])[1+floor(random()*3)::int],
 now()-random()*interval '18 days','gs://fixture/audio',1,
 (ARRAY[now()-interval '1 hour',now()+interval '2 hours',now()+interval '2 days',NULL])[1+floor(random()*4)::int],
 now(),jsonb_build_object('engine_epoch',1+(random()<0.5)::int,'funding',CASE WHEN random()<0.1 THEN 'byok' END)
 FROM sessions CROSS JOIN generate_series(1,4) i WHERE uid<'u190';
 DELETE FROM schema_sessionstore WHERE name='027_cover_due.sql';
 DROP INDEX session_cover_due`)
	if err := s.Migrate(ctx); err == nil || !strings.Contains(err.Error(), "build session_cover_due concurrently") {
		t.Fatalf("expected prebuild requirement, got %v", err)
	}
	check := func() {
		t.Helper()
		const compare = `SELECT ARRAY(SELECT ROW(uid,oldest)::text FROM (` + oldCoverDueSQL + `) a(uid,oldest))
 = ARRAY(SELECT ROW(uid,oldest)::text FROM (` + coverDueSQL + `) b(uid,oldest))`
		for _, after := range []string{"", "u050", "u100", "u150", "u190", "u200"} {
			for _, limit := range []int{1, 50, 200} {
				var equal bool
				if err := s.pool.QueryRow(ctx, compare, after, s.locked.From, s.locked.Until, limit).Scan(&equal); err != nil || !equal {
					t.Fatalf("after %q limit %d equal %v: %v", after, limit, equal, err)
				}
			}
		}
	}
	check()
	raw, err := migrations.ReadFile("migrations/027_cover_due.sql")
	if err != nil {
		t.Fatal(err)
	}
	exec(`CREATE INDEX session_cover_due ON session_chunks (uid) WHERE state='failed'`)
	if err := s.Migrate(ctx); err == nil || !strings.Contains(err.Error(), "invalid session_cover_due index") {
		t.Fatalf("expected a refusal of another predicate, got %v", err)
	}
	exec(`DROP INDEX session_cover_due`)
	lines := strings.Split(string(raw), "\n")
	exec(strings.TrimPrefix(lines[1], "-- ") + " " + strings.TrimPrefix(lines[2], "-- "))
	if err := s.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	check()

	// A long unrelated history must not turn either branch into an owner scan.
	exec(`INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state)
 SELECT 'u001','1',i,1,2,'complete' FROM generate_series(1,10000) i;
 ANALYZE sessions; ANALYZE session_chunks`)
	for mode, plan := range uploadPlans(t, s, coverDueSQL, "", s.locked.From, s.locked.Until, 50) {
		indexes := map[string]bool{}
		plan.walk(func(n uploadPlanNode) { indexes[n.Index] = true })
		for _, name := range []string{"session_unfunded_expiry", "session_cover_due"} {
			if !indexes[name] {
				t.Errorf("%s plan missing %s: %v", mode, name, indexes)
			}
		}
	}
}
