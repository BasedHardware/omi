package sessionstore

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const retentionDay = 24 * time.Hour

type retentionFixture struct {
	t    *testing.T
	s    *Store
	q    *queue.Store
	conn *pgxpool.Conn
}

func newRetentionFixture(t *testing.T) retentionFixture {
	t.Helper()
	s, q := testStore(t)
	s.locked = session.LockedUploads{} // The real hours would hold rows back on some days of the year.
	conn, err := s.pool.Acquire(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(conn.Release)
	return retentionFixture{t: t, s: s, q: q, conn: conn}
}

func (f retentionFixture) exec(sql string, args ...any) {
	f.t.Helper()
	if _, err := f.s.pool.Exec(f.t.Context(), sql, args...); err != nil {
		f.t.Fatalf("%s: %v", sql, err)
	}
}

// settled adds an owner with one published session and n saved pieces that everything is done with.
func (f retentionFixture) settled(uid string, n int, age time.Duration) {
	f.t.Helper()
	f.exec(`INSERT INTO queue_tenants(uid) VALUES ($1)`, uid)
	f.exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,
 last_chunk_at,last_result_at,summary_at) SELECT $1,'session','card',0,1000,3,3,at,at,at
 FROM (SELECT now()-$2::float8*interval '1 second' AS at) a`, uid, age.Seconds())
	f.exec(`INSERT INTO session_chunks(uid,session_id,chunk_key,state,capture_start_s,capture_end_s,received_at,settled_at,
 audio_state,result,result_revision,object_uri,object_generation,metadata,upload_ids)
 SELECT $1,'session','piece'||i,'complete',i,i+1,at,at,'saved','{}',3,'gs://bucket/session-staging/owners/x',
 (extract(epoch FROM at)*1000000)::bigint,'{"source":"omi"}',ARRAY['upload']
 FROM generate_series(1,$2::int) i,(SELECT now()-$3::float8*interval '1 second' AS at) a`, uid, n, age.Seconds())
}

// hold begins someone else's transaction. It ends with the test, or the pool could not close.
func (f retentionFixture) hold() pgx.Tx {
	f.t.Helper()
	tx, err := f.s.pool.Begin(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	f.t.Cleanup(func() {
		if err := tx.Rollback(context.WithoutCancel(f.t.Context())); err != nil && !errors.Is(err, pgx.ErrTxClosed) {
			f.t.Error(err)
		}
	})
	return tx
}

func (f retentionFixture) left(uid string) int {
	f.t.Helper()
	var n int
	if err := f.s.pool.QueryRow(f.t.Context(), "SELECT count(*) FROM session_chunks WHERE uid=$1", uid).Scan(&n); err != nil {
		f.t.Fatal(err)
	}
	return n
}

func retentionPolicy() RetentionPolicy {
	return RetentionPolicy{Age: 21 * retentionDay, Rows: 500, StatementTimeout: 5 * time.Second}
}

// walk runs batches until the table was read once.
func (f retentionFixture) walk(policy RetentionPolicy) (total RetentionBatch, batches int) {
	f.t.Helper()
	var at RetentionCursor
	for !total.Done {
		batch, err := f.s.PruneChunks(f.t.Context(), f.conn.Conn(), time.Now(), &at, policy)
		if err != nil || batch.Eligible > policy.Rows || batch.Deleted > batch.Eligible {
			f.t.Fatalf("%+v %v", batch, err)
		}
		total.Eligible, total.Deleted, total.Done = total.Eligible+batch.Eligible, total.Deleted+batch.Deleted, batch.Done
		if batches++; batches > 1000 {
			f.t.Fatal("the walk does not end")
		}
	}
	return total, batches
}

func TestRetentionPolicyBounds(t *testing.T) {
	for name, change := range map[string]func(*RetentionPolicy){
		"zero age":        func(p *RetentionPolicy) { p.Age = 0 },
		"under the floor": func(p *RetentionPolicy) { p.Age = RetentionFloor - time.Nanosecond },
		"no rows":         func(p *RetentionPolicy) { p.Rows = 0 },
		"too many rows":   func(p *RetentionPolicy) { p.Rows = MaxRetentionRows + 1 },
		"no timeout":      func(p *RetentionPolicy) { p.StatementTimeout = 0 },
	} {
		policy := retentionPolicy()
		change(&policy)
		// It refuses before it uses the connection.
		if _, err := (&Store{}).PruneChunks(t.Context(), nil, time.Now(), &RetentionCursor{}, policy); !errors.Is(err, ErrRetentionSetting) {
			t.Errorf("%s: %v", name, err)
		}
	}
	policy := retentionPolicy()
	policy.Age, policy.Rows = RetentionFloor, MaxRetentionRows
	if err := policy.check(); err != nil {
		t.Fatal(err)
	}
	change := time.Date(2027, 1, 28, 0, 0, 0, 0, time.UTC)
	if copyLife(change.Add(-time.Second)) != longCopyLife || copyLife(change) != shortCopyLife {
		t.Fatal("stored copies outlive the row")
	}
}

// Every audio state must be decided on: a new one is kept until someone adds it here.
func TestPrunableAudioStatesAreFinal(t *testing.T) {
	kept := []string{"no_retained_text", "conflict", "row_sync_off", "unlisted_card", "gone"}
	all := slices.Sorted(slices.Values(append(kept, prunableAudioStates()...)))
	if !slices.Equal(all, slices.Sorted(slices.Values(AudioStates()))) {
		t.Fatalf("undecided audio state: %v", all)
	}
	for _, state := range prunableAudioStates() {
		if strings.Contains(unsettledAudio, "'"+state+"'") {
			t.Errorf("the saver still asks for %s", state)
		}
	}
}

func TestPruneChunksKeepsWhateverIsStillNeeded(t *testing.T) {
	f := newRetentionFixture(t)
	const old = 100 * retentionDay
	kept := map[string]string{
		// The piece itself.
		"silent":              "UPDATE session_chunks SET state='silent',session_id=NULL WHERE uid=$1",
		"pending":             "UPDATE session_chunks SET state='pending' WHERE uid=$1",
		"reserved":            "UPDATE session_chunks SET state='reserved',lease_until=now() WHERE uid=$1",
		"failed":              "UPDATE session_chunks SET state='failed' WHERE uid=$1",
		"native record":       "UPDATE session_chunks SET kind='native_record' WHERE uid=$1",
		"no settlement":       "UPDATE session_chunks SET settled_at=NULL WHERE uid=$1",
		"ambiguous retention": "UPDATE session_chunks SET retention_ambiguous=true WHERE uid=$1",
		"waiting sibling":     "UPDATE session_chunks SET state='pending' WHERE uid=$1 AND chunk_key='piece1'",
		"failed sibling":      "UPDATE session_chunks SET state='failed' WHERE uid=$1 AND chunk_key='piece1'",
		"admission part":      "INSERT INTO session_external_receipts(uid,content_id,epoch,handle,keys) VALUES ($1,repeat('c',64),1,'other',ARRAY['piece1','piece2'])",
		// Its audio.
		"audio unsettled":    "UPDATE session_chunks SET audio_state=NULL WHERE uid=$1",
		"audio conflict":     "UPDATE session_chunks SET audio_state='conflict' WHERE uid=$1",
		"audio no text":      "UPDATE session_chunks SET audio_state='no_retained_text' WHERE uid=$1",
		"audio row sync off": "UPDATE session_chunks SET audio_state='row_sync_off' WHERE uid=$1",
		"audio unlisted":     "UPDATE session_chunks SET audio_state='unlisted_card' WHERE uid=$1",
		"audio gone":         "UPDATE session_chunks SET audio_state='gone' WHERE uid=$1",
		"purge due":          "UPDATE session_chunks SET staging_purge_at=now()-interval '90 days' WHERE uid=$1",
		"purge later":        "UPDATE session_chunks SET staging_purge_at=now()+interval '1 day' WHERE uid=$1",
		"purge if refused":   "UPDATE session_chunks SET staging_purge_if_refused_at=now() WHERE uid=$1",
		"held copy":          "UPDATE session_chunks SET object_uri='gs://bucket/x/session-held/owners/a/b' WHERE uid=$1",
		"held copy intent":   `UPDATE session_chunks SET metadata=metadata||'{"coldline_intent":"2026-01-01T00:00:00Z"}' WHERE uid=$1`,
		"newer copy":         "UPDATE session_chunks SET object_generation=(extract(epoch FROM now()-interval '1 day')*1000000)::bigint WHERE uid=$1",
		// What a settlement, a backfill or a retry still reads from it.
		"journal":        `UPDATE session_chunks SET metadata=metadata||'{"journal_generation":1}' WHERE uid=$1`,
		"journal file":   `UPDATE session_chunks SET metadata=metadata||'{"journal_content":"a"}' WHERE uid=$1`,
		"server hold":    `UPDATE session_chunks SET metadata=metadata||'{"hold_content":"a"}' WHERE uid=$1`,
		"speech due":     `UPDATE session_chunks SET metadata=metadata||'{"speech_due":1}' WHERE uid=$1`,
		"second error":   `UPDATE session_chunks SET metadata=metadata||'{"second_error_due":1}' WHERE uid=$1`,
		"reserved quota": `UPDATE session_chunks SET metadata=metadata||'{"free_reserved":5}' WHERE uid=$1`,
		"rescue budget":  `UPDATE session_chunks SET metadata=metadata||'{"vendor_resend":"recovered"}' WHERE uid=$1`,
		"phone retry":    `UPDATE session_chunks SET metadata=metadata||'{"phone_retry":true}' WHERE uid=$1`,
		"refused retry":  `UPDATE session_chunks SET metadata=metadata||'{"phone_retry_blocked":true}' WHERE uid=$1`,
		// Its session.
		"deleted":          "UPDATE sessions SET deleted_at=now()-interval '90 days' WHERE uid=$1",
		"empty":            "UPDATE sessions SET empty_at=now() WHERE uid=$1",
		"unflushed":        "UPDATE sessions SET revision=4,dirty_since=now() WHERE uid=$1",
		"never published":  "UPDATE sessions SET revision=0,flushed=0 WHERE uid=$1",
		"no conversation":  "UPDATE sessions SET conversation_id=NULL WHERE uid=$1",
		"no name":          "UPDATE sessions SET conversation_id='' WHERE uid=$1",
		"no notes yet":     "UPDATE sessions SET summary_at=NULL WHERE uid=$1",
		"save owed":        "UPDATE sessions SET audio_retry_at=now()-interval '90 days' WHERE uid=$1",
		"new chunk":        "UPDATE sessions SET last_chunk_at=now()-interval '20 days' WHERE uid=$1",
		"new result":       "UPDATE sessions SET last_result_at=now()-interval '20 days' WHERE uid=$1",
		"record session":   "UPDATE sessions SET kind='native_record' WHERE uid=$1",
		"owner refused":    "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ($1,now(),1,'',true,false)",
		"owner deleting":   "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ($1,now(),1,'',true,true)",
		"owner sync off":   "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting,purge_staging) VALUES ($1,now(),1,'',false,false,true)",
		"account purge":    "INSERT INTO session_privacy_purges(uid) VALUES ($1)",
		"card purge":       "INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ($1,'card')",
		"session purge":    "INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ($1,'session')",
		"target purge":     "WITH t AS (UPDATE sessions SET target_conversation_id='target' WHERE uid=$1) INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ($1,'target')",
		"card hold":        "INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ($1,'card',true)",
		"session hold":     "INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ($1,'session',true)",
		"active recording": activeRecording("session_id", "session"),
		"card recording":   activeRecording("conversation_id", "card"),
	}
	gone := map[string]string{
		"plain":              "",
		"no words":           "UPDATE session_chunks SET audio_state='no_words' WHERE uid=$1",
		"copy missing":       "UPDATE session_chunks SET audio_state='staged_missing' WHERE uid=$1",
		"settled sync off":   "UPDATE session_chunks SET audio_state='sync_off' WHERE uid=$1",
		"unsupported":        "UPDATE session_chunks SET audio_state='unsupported_protection' WHERE uid=$1",
		"copy purged":        "UPDATE session_chunks SET object_uri=NULL,object_generation=NULL WHERE uid=$1",
		"no metadata":        "UPDATE session_chunks SET metadata=NULL WHERE uid=$1",
		"settled quota":      `UPDATE session_chunks SET metadata=metadata||'{"free_reserved":5,"free_settled":true}' WHERE uid=$1`,
		"other card purge":   "INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ($1,'unrelated')",
		"old account purge":  "INSERT INTO session_privacy_purges(uid,finished_at) VALUES ($1,now())",
		"open retention":     "INSERT INTO session_record_retention(uid,conversation_id,blocked) VALUES ($1,'card',false)",
		"other recording":    activeRecording("session_id", "unrelated"),
		"finished recording": strings.Replace(strings.Replace(activeRecording("session_id", "session"), "'open'", "'silent'", 1), ",now())", ",NULL)", 1),
	}
	for _, cases := range []map[string]string{kept, gone} {
		for uid, change := range cases {
			f.settled(uid, 2, old)
			if change != "" {
				f.exec(change, uid)
			}
		}
	}
	f.exec(`INSERT INTO session_external_parts(uid,content_id,epoch,chunk_key,payload) SELECT 'admission part',repeat('c',64),1,k,'{}' FROM unnest(ARRAY['piece1','piece2']) k`)
	dry := retentionPolicy()
	dry.DryRun = true
	if total, _ := f.walk(dry); total.Eligible != 2*len(gone) || total.Deleted != 0 {
		t.Errorf("dry run: %+v, want %d eligible", total, 2*len(gone))
	}
	for uid := range gone {
		if f.left(uid) != 2 {
			t.Errorf("a dry run deleted %q", uid)
		}
	}
	if total, _ := f.walk(retentionPolicy()); total.Eligible != 2*len(gone) || total.Deleted != 2*len(gone) {
		t.Errorf("%+v, want %d deleted", total, 2*len(gone))
	}
	for uid := range kept {
		if f.left(uid) != 2 {
			t.Errorf("deleted %q", uid)
		}
	}
	for uid := range gone {
		if f.left(uid) != 0 {
			t.Errorf("kept %q", uid)
		}
	}
	var sessions int
	if err := f.s.pool.QueryRow(t.Context(), "SELECT count(*) FROM sessions").Scan(&sessions); err != nil || sessions != len(kept)+len(gone) {
		t.Fatal("the session row must stay: a later purge fences its time", sessions, err)
	}
}

func activeRecording(column, value string) string {
	conversation, id := "other", "other"
	if column == "session_id" {
		id = value
	} else {
		conversation = value
	}
	return `INSERT INTO recordings(uid,span_id,origin_id,conversation_id,session_id,engine,state,observed_at,deadline_at)
 VALUES ($1,'span','origin','` + conversation + `','` + id + `','go','open',now(),now())`
}

func TestPruneChunksAgeBoundaries(t *testing.T) {
	f := newRetentionFixture(t)
	const minute = time.Minute
	life := copyLife(time.Now())
	window := max(21*retentionDay, life)
	// This window of locked copies is between 30 and 40 days old.
	f.s.locked = session.LockedUploads{From: time.Now().Add(-40 * retentionDay), Until: time.Now().Add(-30 * retentionDay)}
	for uid, age := range map[string]time.Duration{
		"kept new": window - minute, "gone old": window + minute,
		"kept locked": 35 * retentionDay, "gone unlocked": 29 * retentionDay, "gone before lock": 41 * retentionDay,
	} {
		f.settled(uid, 1, age)
	}
	// Any one newer time keeps the row.
	for _, column := range []string{"received_at", "settled_at"} {
		f.settled("kept "+column, 1, 90*retentionDay)
		f.exec("UPDATE session_chunks SET "+column+"=now()-$2::float8*interval '1 second' WHERE uid=$1", "kept "+column, (21*retentionDay - minute).Seconds())
	}
	// An original file beside a purged copy lives as long as any other.
	f.settled("kept original", 1, life-minute)
	f.exec("UPDATE session_chunks SET object_uri=NULL,object_generation=NULL,settled_at=now()-interval '90 days' WHERE uid='kept original'")
	f.exec("UPDATE sessions SET last_chunk_at=now()-interval '90 days',last_result_at=NULL WHERE uid='kept original'")
	floor := retentionPolicy()
	floor.Age = RetentionFloor
	f.walk(floor)
	f.walk(retentionPolicy())
	rows, err := f.s.pool.Query(t.Context(), "SELECT uid FROM session_chunks ORDER BY uid")
	if err != nil {
		t.Fatal(err)
	}
	left, err := pgx.CollectRows(rows, pgx.RowTo[string])
	if err != nil {
		t.Fatal(err)
	}
	want := []string{"kept locked"}
	if life > RetentionFloor {
		want = []string{"kept locked", "kept new", "kept original", "kept received_at", "kept settled_at"}
	}
	// The floor walk may take what is past 14 days once the bucket keeps copies for only a week.
	if life > RetentionFloor && !slices.Equal(left, slices.DeleteFunc(want, func(uid string) bool { return uid == "kept settled_at" })) ||
		life <= RetentionFloor && !slices.Equal(left, want) {
		t.Fatalf("left %q", left)
	}
}

// A copy that was locked goes once no lock can still hold it.
func TestPruneChunksAfterTheLockedCopies(t *testing.T) {
	f := newRetentionFixture(t)
	f.s.locked = session.LockedUploads{From: time.Now().Add(-70 * retentionDay), Until: time.Now().Add(-50 * retentionDay)}
	f.settled("kept", 1, lockedCopyLife-time.Minute)
	f.settled("gone", 1, lockedCopyLife+time.Minute)
	f.walk(retentionPolicy())
	if f.left("kept") != 1 || f.left("gone") != 0 {
		t.Fatal(f.left("kept"), f.left("gone"))
	}
}

func TestPruneChunksIsBoundedAndEnds(t *testing.T) {
	f := newRetentionFixture(t)
	f.settled("a", 23, 100*retentionDay)
	f.settled("b", 7, 100*retentionDay)
	f.settled("new", 5, retentionDay)
	policy := retentionPolicy()
	policy.Rows = 10
	for _, dry := range []bool{true, false} {
		policy.DryRun = dry
		total, batches := f.walk(policy)
		if total.Eligible != 30 || batches != 4 || !dry && total.Deleted != 30 {
			t.Fatalf("dry=%t %+v in %d batches", dry, total, batches)
		}
	}
	if f.left("a")+f.left("b") != 0 || f.left("new") != 5 {
		t.Fatal("wrong rows left")
	}
	// Nothing to do still ends, and a finished walk starts again.
	if total, batches := f.walk(policy); total.Eligible != 0 || batches != 1 {
		t.Fatal(total, batches)
	}
}
