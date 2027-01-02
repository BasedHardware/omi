package sessionstore

import (
	"testing"
	"time"
)

func TestOweAudioPlanAndSplit(t *testing.T) {
	t.Parallel()
	s, _ := testStore(t)
	ctx := t.Context()
	c, err := s.pool.Acquire(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer c.Release()
	conn := c.Conn()
	if _, err = conn.Exec(ctx, `
 INSERT INTO queue_tenants(uid) VALUES ('a'),('b');
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
 SELECT 'a',i::text,i::text,0,1,1,1 FROM generate_series(1,4096) i;
 INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_result_at)
 SELECT uid,'same','card',0,1,1,1,'2026-12-25' FROM queue_tenants WHERE uid IN ('a','b');
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s,received_at,audio_state,result,object_uri,object_generation)
 SELECT 'a','same',i::text,'complete',0,1,'2026-11-01','conflict','{}','gs://test',1 FROM generate_series(1,40000) i;
 INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s,received_at,result,object_uri,object_generation)
 SELECT CASE WHEN i=50001 THEN 'b' ELSE 'a' END,'same','new'||i,'complete',0,1,
 CASE WHEN i<=25000 THEN '2026-12-25 23:59:30Z'::timestamptz ELSE '2026-12-26 00:00Z'::timestamptz END,
 '{}','gs://test',1 FROM generate_series(1,50001) i;
 ANALYZE session_chunks; ANALYZE sessions;
 SET enable_seqscan=off; SET enable_bitmapscan=off; SET plan_cache_mode=force_generic_plan;
 SET statement_timeout='5s'; SET lock_timeout='2s'`); err != nil {
		t.Fatal(err)
	}
	a := AudioRepair{Conn: conn}
	// PostgreSQL may use either age index. The covering one is enough once a later release drops the old one.
	for _, drop := range []string{"", "DROP INDEX session_audio_age"} {
		if _, err = conn.Exec(ctx, drop); err != nil {
			t.Fatal(err)
		}
		for _, undo := range []bool{false, true} {
			var index string
			if err = a.CheckPlans(ctx, !undo, undo, func(p AudioPlanCheck) error {
				if p.Step == "inventory" {
					index = p.Index
				}
				return nil
			}); err != nil {
				t.Fatal(err)
			}
			if !undo && !isAudioAge(index) || !undo && drop != "" && index != "session_audio_age_cover" {
				t.Fatalf("after %q the inventory reads %q", drop, index)
			}
		}
	}
	now := time.Date(2026, 12, 27, 0, 0, 0, 0, time.UTC)
	edge := now.Add(-24 * time.Hour)
	a.Start(now, edge.Add(-30*time.Second))
	end := edge.Add(30 * time.Second)
	for _, want := range []time.Time{edge.Add(-30 * time.Second), edge, end} {
		if err = a.Read(ctx, now, time.Time{}, time.Minute, false); err != nil || !a.Report.Next.Equal(want) {
			t.Fatal(err, a.Report.Next, want)
		}
	}
	if a.Report.Total != (AudioCounts{Sessions: 2, People: 2, Pieces: 50001}) || a.Report.Expiry["2027-01-08"].Sessions != 1 || a.Report.Expiry["2027-01-09"].Sessions != 2 || a.Report.Rows < 100002 || a.Report.Rows > 200004 {
		t.Fatal(err, a.Report, a.Report.Rows)
	}
	if _, err = conn.Exec(ctx, "UPDATE session_chunks SET received_at=$1 WHERE received_at=$2", edge, edge.Add(-30*time.Second)); err != nil {
		t.Fatal(err)
	}
	a.Start(now, edge)
	if err = a.Read(ctx, now, time.Time{}, time.Minute, false); err == nil || a.Report.Total.Pieces != 0 || !a.Report.Next.Equal(edge) {
		t.Fatal("unsplittable tie advanced checkpoint")
	}
	if _, err = conn.Exec(ctx, "DROP INDEX session_audio_age_cover; DROP INDEX session_audio_retry"); err != nil {
		t.Fatal(err)
	}
	for _, undo := range []bool{false, true} {
		if err = a.CheckPlans(ctx, false, undo, func(AudioPlanCheck) error { return nil }); err == nil {
			t.Fatal("accepted missing index")
		}
	}
}

func TestOweAudioCutover(t *testing.T) {
	t.Parallel()
	day := 24 * time.Hour
	cut := time.Date(2027, 1, 11, 18, 0, 0, 0, time.UTC)
	if !oldestAudio(cut.Add(-time.Second)).Equal(cut.Add(-14*day-time.Second)) || !oldestAudio(cut).Equal(cut.Add(-7*day)) {
		t.Fatal("staging age")
	}
	for _, d := range []int{-15, -14, -12, -7, -6, 0} {
		if !audioExpiry(cut.Add(time.Duration(d) * day)).Equal(cut.Add(time.Duration(max(d+7, min(d+14, 0))) * day)) {
			t.Fatal(d)
		}
	}
	a := AudioRepair{}
	a.Start(cut, time.Time{})
	a.count(audioPiece{written: cut.Add(-7 * day)}, cut, time.Time{}, false)
	a.count(audioPiece{written: cut, skip: "marked"}, cut, time.Time{}, false)
	a.count(audioPiece{written: cut}, cut, cut.Add(7*day), false)
	if a.Report.Marked["2027-01-18"] != 1 || a.Report.Skipped["expired"] != 1 || a.Report.Skipped["after_cutoff"] != 1 {
		t.Fatal(a.Report)
	}
}
