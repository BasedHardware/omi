package main

import (
	"context"
	"fmt"
	"net/http"
	"strconv"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// expireHolds makes every held session due, as if its wait had passed.
func expireHolds(p *recordPublisher) {
	for target, hold := range p.parked {
		hold.until = time.Now().Add(-time.Second)
		p.parked[target] = hold
	}
}

func TestPublicationDelayDoublesPerFailure(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		err          error
		waited, want time.Duration
		failures     int
	}{
		{session.ErrInitializeAbsent, time.Second, 30 * time.Second, 5},
		{session.ErrMissingBinding, 2 * time.Minute, 2 * time.Minute, 1},
		{session.ErrInitializeAbsent, 48 * time.Hour, 15 * time.Minute, 1},
		{context.DeadlineExceeded, 48 * time.Hour, 30 * time.Second, 1},
		{context.DeadlineExceeded, 48 * time.Hour, time.Minute, 2},
		{context.DeadlineExceeded, 48 * time.Hour, 8 * time.Minute, 5},
		{context.DeadlineExceeded, 48 * time.Hour, 15 * time.Minute, 6},
		{context.DeadlineExceeded, 48 * time.Hour, 15 * time.Minute, 5000},
	} {
		if got := publicationDelay(tc.err, tc.waited, tc.failures); got != tc.want {
			t.Errorf("%v after %v and %d failures: %v, want %v", tc.err, tc.waited, tc.failures, got, tc.want)
		}
	}
}

func TestPublicationHoldEndsWithNewText(t *testing.T) {
	t.Parallel()
	now := time.Now()
	p := recordPublisher{}
	row := sessionprivacy.PublicationCandidate{UID: "a", ID: "s", Since: now, Revision: 1}
	wait := func(want time.Duration) {
		t.Helper()
		p.failed(row, context.DeadlineExceeded, now)
		if got := p.parked[row.PublicationTarget].until.Sub(now); got != want {
			t.Fatalf("wait = %v, want %v", got, want)
		}
	}
	page := []sessionprivacy.PublicationCandidate{row}
	wait(30 * time.Second)
	if len(p.selectPage(page, now.Add(29*time.Second))) != 0 || len(p.selectPage(page, now.Add(30*time.Second))) != 1 {
		t.Fatal("first retry was not due at 30 seconds")
	}
	// Waiting for a turn after the hold must not lose the count.
	p.sweep(now.Add(time.Minute))
	wait(time.Minute)
	page[0].Revision = 2
	if len(p.selectPage(page, now)) != 1 {
		t.Fatal("new text waited for the old revision's hold")
	}
	row = page[0]
	wait(30 * time.Second)
	p.park(row, now)
	page[0].Revision = 3
	if len(p.selectPage(page, now)) != 0 {
		t.Fatal("new text ended a rollover's park")
	}
}

func TestOversizedHoldOutlastsNewText(t *testing.T) {
	t.Parallel()
	now := time.Now()
	p := recordPublisher{}
	row := sessionprivacy.PublicationCandidate{UID: "a", ID: "s", Since: now, Revision: 1}
	for i, want := range []time.Duration{time.Hour, 2 * time.Hour, 4 * time.Hour, 8 * time.Hour, 8 * time.Hour} {
		row.Revision = int64(i + 1)
		p.failed(row, fmt.Errorf("flush: %w", docstore.ErrFieldSize), now)
		if got := p.parked[row.PublicationTarget].until.Sub(now); got < want || got >= want+15*time.Minute {
			t.Fatalf("wait %d = %v, want %v", i, got, want)
		}
	}
	row.Revision++
	page := []sessionprivacy.PublicationCandidate{row}
	due := p.parked[row.PublicationTarget].until
	if len(p.selectPage(page, due.Add(-time.Second))) != 0 || len(p.selectPage(page, due)) != 1 {
		t.Fatal("an oversized transcript must wait out its hold and then be tried again")
	}
	// A different failure returns to the usual rule.
	p.failed(row, context.DeadlineExceeded, now)
	page[0].Revision++
	if len(p.selectPage(page, now)) != 1 {
		t.Fatal("new text waited for a timeout's hold")
	}
}

// Forty sessions that always fail together must not all return in the same minute.
func TestLongestPublicationWaitsSpread(t *testing.T) {
	t.Parallel()
	now := time.Now()
	p := recordPublisher{}
	perMinute := map[int]int{}
	for i := range 40 {
		row := sessionprivacy.PublicationCandidate{UID: "a", ID: fmt.Sprint("s", i), Since: now}
		for range 10 {
			p.failed(row, context.DeadlineExceeded, now)
		}
		wait := p.parked[row.PublicationTarget].until.Sub(now)
		if wait > 15*time.Minute || wait <= 10*time.Minute {
			t.Fatalf("wait %v", wait)
		}
		perMinute[int(wait.Minutes())]++
	}
	for at, sessions := range perMinute {
		if sessions > 16 {
			t.Errorf("%d of 40 sessions retry in minute %d", sessions, at)
		}
	}
	if len(perMinute) < 5 {
		t.Errorf("retries fall in only %d minutes", len(perMinute))
	}
}

func TestFiftyFailingSessionsDoNotDelayAFreshOne(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	ctx := t.Context()
	// Every session looks fresh and has its own owner, so neither the lanes nor the
	// owner turns tell the failing ones apart.
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) SELECT 'bad-'||i FROM generate_series(1,50) i;
		INSERT INTO queue_tenants(uid) VALUES ('fresh');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
			SELECT 'bad-'||i,'s',EXTRACT(EPOCH FROM now())-5,EXTRACT(EPOCH FROM now())-1 FROM generate_series(1,50) i;
		CREATE FUNCTION fail_bad() RETURNS trigger LANGUAGE plpgsql AS $$
		BEGIN
			IF NEW.uid LIKE 'bad-%' THEN RAISE EXCEPTION 'unavailable'; END IF;
			RETURN NEW;
		END $$;
		CREATE TRIGGER fail_bad BEFORE UPDATE OF empty_at ON sessions
			FOR EACH ROW EXECUTE FUNCTION fail_bad();
	`); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{publicationSchedule: newPublicationSchedule(prometheus.NewRegistry())}}
	failures := s.records.failures.WithLabelValues("rejected")
	for len(s.records.parked) < 50 {
		if err := s.publish(ctx); err == nil {
			t.Fatal("a pass learned of no failing session")
		}
	}
	checkSessionFailures(t, failures, 50)
	if err := s.publish(ctx); err != nil {
		t.Fatalf("held sessions were tried early: %v", err)
	}
	// The worst moment: all fifty come due together. A pass gives each worker one
	// of them, so a session finishing during that pass waits for one attempt.
	expireHolds(s.records)
	if err := s.publish(ctx); err == nil {
		t.Fatal("no retry ran")
	}
	checkSessionFailures(t, failures, 50+publicationWorkers)
	if _, err := b.pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
		VALUES ('fresh','s',EXTRACT(EPOCH FROM now())-5,EXTRACT(EPOCH FROM now())-1)`); err != nil {
		t.Fatal(err)
	}
	page, _, err := b.privacy.PublicationPage(ctx, time.Now(), s.records.cursor)
	if err != nil {
		t.Fatal(err)
	}
	if first := s.records.selectPage(page, time.Now()); len(first) != 1+publicationWorkers || first[0].UID != "fresh" {
		t.Fatalf("fresh session was not first of %d", len(first))
	}
	if err := s.publish(ctx); err == nil || b.count("SELECT count(*) FROM sessions WHERE uid='fresh' AND empty_at IS NOT NULL") != 1 {
		t.Fatalf("fresh session did not publish in the next pass: %v", err)
	}
	// Nothing is dropped: once the cause is gone, every one of them publishes.
	if _, err := b.pool.Exec(ctx, "DROP TRIGGER fail_bad ON sessions"); err != nil {
		t.Fatal(err)
	}
	for range 50/publicationWorkers + 1 {
		expireHolds(s.records)
		if err := s.publish(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if got := b.count("SELECT count(*) FROM sessions WHERE empty_at IS NULL"); got != 0 || len(s.records.parked) != 0 {
		t.Fatalf("%d sessions never published, %d still held", got, len(s.records.parked))
	}
}

func TestSizeRetriesSpreadAcrossReplicas(t *testing.T) {
	now := time.Now()
	var replicas [2]recordPublisher
	var page []sessionprivacy.PublicationCandidate
	var distinct int
	for i := range 100 {
		row := sessionprivacy.PublicationCandidate{UID: "a", ID: fmt.Sprint(i), Revision: 1}
		page = append(page, row)
		for j := range replicas {
			replicas[j].failed(row, docstore.ErrFieldSize, now)
		}
		if replicas[0].parked[row.PublicationTarget].until != replicas[1].parked[row.PublicationTarget].until {
			distinct++
		}
	}
	if distinct == 0 {
		t.Fatal("replicas share the same first retry deadlines")
	}
	page = append(page, sessionprivacy.PublicationCandidate{UID: "fresh", ID: "s", Fresh: true, Since: now})
	for i := range replicas {
		p := &replicas[i]
		due := now.Add(75 * time.Minute)
		for tick, want := range []int{2, 1, 2} {
			selected := p.selectPage(page, due.Add(time.Duration(tick)*heavyInterval/2))
			if len(selected) != want || selected[0].UID != "fresh" {
				t.Fatalf("replica %d tick %d selected %v", i, tick, selected)
			}
		}
	}
}

func TestRestartPacesUnfinishedFlushes(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx := t.Context()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.settle()
	if err := f.runtime.publish(ctx); err != nil { // Bind the recording.
		t.Fatal(err)
	}
	// Crash between the first flush marker and its acknowledgement. Only
	// the age and attempt marker survive for the 100 old size failures.
	if _, err := f.pool.Exec(ctx, `
		UPDATE sessions SET last_chunk_at=to_timestamp(capture_end_s+1),first_flush_started_at=now();
		INSERT INTO queue_tenants(uid) VALUES ('a');
		INSERT INTO sessions(uid,session_id,conversation_id,live,capture_start_s,capture_end_s,last_chunk_at,
			revision,flushed,first_flush_started_at,dirty_since,last_result_at)
			SELECT 'a',i::text,i::text,true,extract(epoch FROM intake)-61,extract(epoch FROM intake)-1,intake,
				2,i%2,now()-interval '50 minutes',intake,now()-interval '1 minute'
			FROM generate_series(1,100) i, (SELECT now()-interval '1 hour' AS intake) t;
	`); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	page, _, err := f.privacy.PublicationPage(ctx, now, sessionprivacy.PublicationCursor{})
	if err != nil || len(page) != 101 {
		t.Fatalf("candidates = %d, %v", len(page), err)
	}
	for range 2 {
		p := recordPublisher{}
		if rows := p.selectPage(page, now); len(rows) != 1 || rows[0].ID != f.sid || !rows[0].Fresh {
			t.Fatalf("first pass selected %v", rows)
		}
		rows := p.selectPage(page, now.Add(time.Minute))
		if len(rows) != 1+recoveryBatch || rows[0].ID != f.sid || !rows[1].Fresh || !p.parked[rows[1].PublicationTarget].recovery {
			t.Fatalf("recovery selected %v", rows)
		}
	}
	f.runtime.records = &recordPublisher{writer: f.runtime.records.writer}
	if err := f.runtime.publish(ctx); err != nil {
		t.Fatal(err)
	}
	if got := f.transcript(); len(got) != 1 || got[0] != "Batch words." || f.state().dirty || len(f.runtime.records.parked) != 100 {
		t.Fatalf("first pass: transcript %v, state %+v, held %d", got, f.state(), len(f.runtime.records.parked))
	}
}

func TestRestartRecoveryDirtyWindow(t *testing.T) {
	b := openRecordBench(t, true)
	ctx := t.Context()
	now := time.Now().Truncate(time.Second)
	if _, err := b.pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ('a')"); err != nil {
		t.Fatal(err)
	}
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,last_chunk_at,revision,
			first_flush_started_at,dirty_since,last_result_at)
		VALUES ('a','s','c',1,2,$1::timestamptz-interval '15 minutes',1,
			$1-interval '14 minutes',$1-interval '15 minutes',$1-interval '1 minute')`, now); err != nil {
		t.Fatal(err)
	}
	pageAt := func(at time.Time) []sessionprivacy.PublicationCandidate {
		t.Helper()
		page, _, err := b.privacy.PublicationPage(ctx, at, sessionprivacy.PublicationCursor{})
		if err != nil || len(page) != 1 {
			t.Fatalf("candidates = %v, %v", page, err)
		}
		return page
	}
	p := recordPublisher{}
	before := now.Add(-time.Microsecond)
	if rows := p.selectPage(pageAt(before), before); len(rows) != 1 || rows[0].Retrying {
		t.Fatalf("young flush delayed: %v", rows)
	}
	page := pageAt(now)
	if page[0].Fresh || !page[0].Retrying || len(p.selectPage(page, now)) != 0 {
		t.Fatalf("expected recovery at exactly 15 minutes: %v", page)
	}
	// A live append changes delivery lag and revision, but preserves dirty_since.
	if _, err := b.pool.Exec(ctx, `
		UPDATE sessions SET capture_end_s=extract(epoch FROM $1::timestamptz)-1,last_chunk_at=$1,live=true,
			revision=revision+1,last_result_at=$1`, now); err != nil {
		t.Fatal(err)
	}
	hold := p.parked[page[0].PublicationTarget]
	hold.until = now.Add(time.Minute)
	p.set(page[0], hold)
	appended := pageAt(now)
	if !appended[0].Fresh || !appended[0].Retrying || len(p.selectPage(appended, now)) != 0 {
		t.Fatalf("append bypassed recovery: %v", appended)
	}
	// A peer flushed the backlog and another result opened a new dirty window.
	if _, err := b.pool.Exec(ctx, "UPDATE sessions SET flushed=revision,revision=revision+1,dirty_since=$1,last_result_at=$1", now); err != nil {
		t.Fatal(err)
	}
	at := now.Add(10 * time.Second)
	if rows := p.selectPage(pageAt(at), at); len(rows) != 1 || rows[0].Retrying {
		t.Fatalf("new dirty window delayed: %v", rows)
	}
}

func TestSizeHoldDoesNotDelayErasure(t *testing.T) {
	b := openRecordBench(t, true)
	ctx := t.Context()
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('a'),('b');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,dirty_since,last_result_at)
			SELECT uid,'s','conv',1,3,2,1,now()-interval '2 minutes',now()-interval '1 minute' FROM queue_tenants;
		INSERT INTO session_chunks(uid,session_id,chunk_key,capture_start_s,capture_end_s,state,result,result_revision)
			SELECT uid,'s',repeat(i::text,64),i,i+1,'complete','{}',i FROM queue_tenants CROSS JOIN generate_series(1,2) i;
	`); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	page, _, err := b.privacy.PublicationPage(ctx, now, sessionprivacy.PublicationCursor{})
	if err != nil || len(page) != 2 {
		t.Fatalf("candidates = %v, %v", page, err)
	}
	p := recordPublisher{}
	for _, row := range page {
		p.failed(row, docstore.ErrFieldSize, now)
	}
	if len(p.selectPage(page, now)) != 0 {
		t.Fatal("size holds missing")
	}
	// An explicit deletion removes the whole session. A protection refusal
	// removes only the unpublished text. Neither waits for a publish pass.
	if err := b.privacy.EnqueueConversation(ctx, "a", "conv"); err != nil {
		t.Fatal(err)
	}
	if err := b.privacy.Apply(ctx, sessionprivacy.Notice{UID: "b", Revision: now.Truncate(time.Microsecond), Refused: true, PurgeStaging: true}); err != nil {
		t.Fatal(err)
	}
	if err := b.privacy.PurgeDue(ctx, sessionprivacy.Eraser{Begin: noHold, Remove: func(context.Context, string, string) error { return nil }}); err != nil {
		t.Fatal(err)
	}
	if b.count("SELECT count(*) FROM sessions WHERE uid='a'") != 0 || b.count("SELECT count(*) FROM session_chunks WHERE uid='a'") != 0 ||
		b.count("SELECT count(*) FROM session_chunks WHERE uid='b' AND (result IS NOT NULL)=(result_revision=1)") != 2 ||
		b.count("SELECT count(*) FROM session_owner_privacy WHERE uid='b' AND withheld_text IS NULL") != 1 {
		t.Fatal("erasure did not finish or removed previously published text")
	}
}

func TestSizeHoldEndsAfterPeerPublishes(t *testing.T) {
	now := time.Now()
	p := recordPublisher{}
	row := sessionprivacy.PublicationCandidate{UID: "a", ID: "s", Since: now, Revision: 1}
	p.failed(row, &docstore.DocumentSizeError{}, now)
	row.Revision++
	row.Since = now.Add(time.Second)
	if len(p.selectPage([]sessionprivacy.PublicationCandidate{row}, row.Since)) != 1 {
		t.Fatal("new publication waited for the previous dirty window")
	}
	p.failed(row, docstore.ErrFieldSize, row.Since)
	if got := p.parked[row.PublicationTarget].failures; got != 1 {
		t.Fatalf("new publication inherited %d failures", got)
	}
}

// Use the real page query and cursor. Advance the one-second publication clock
// without waiting for wall time, and model only the outcomes of writes.
func TestRestartDrainsOrdinaryBacklog(t *testing.T) {
	b := openRecordBench(t, true)
	ctx := t.Context()
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('a');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,last_chunk_at,
			revision,flushed,first_flush_started_at,dirty_since,last_result_at,summary_at)
			SELECT 'a',i::text,i::text,1,2,now()-interval '21 minutes',2,1,now()-interval '1 hour',
				now()-interval '20 minutes',now()-interval '20 minutes'+i*interval '1 millisecond',now()
			FROM generate_series(1,5150) i;
		ANALYZE sessions;`); err != nil {
		t.Fatal(err)
	}
	var p recordPublisher
	start := time.Now()
	ordinary, oversized := 0, 0
	for pass := range 900 {
		now := start.Add(time.Duration(pass) * time.Second)
		p.sweep(now)
		page, next, err := b.privacy.PublicationPage(ctx, now, p.cursor)
		if err != nil {
			t.Fatal(err)
		}
		selected := p.selectPage(page, now)
		p.advance(page, selected, next)
		var done []string
		for _, row := range selected {
			if !row.Retrying || !p.parked[row.PublicationTarget].recovery {
				t.Fatal("unexpected repeat or bypass of recovery")
			}
			id, err := strconv.Atoi(row.ID)
			if err != nil {
				t.Fatal(err)
			}
			if id <= 150 {
				p.failed(row, docstore.ErrFieldSize, now)
				oversized++
				continue
			}
			done = append(done, row.ID)
			delete(p.parked, row.PublicationTarget)
		}
		if len(selected) > 12 {
			t.Fatalf("unbounded recovery burst: %d", len(selected))
		}
		if len(done) != 0 {
			if _, err := b.pool.Exec(ctx, "UPDATE sessions SET flushed=revision,dirty_since=NULL WHERE uid='a' AND session_id=ANY($1)", done); err != nil {
				t.Fatal(err)
			}
			ordinary += len(done)
		}
		if ordinary == 5000 && oversized == 150 {
			t.Logf("drained in %d ticks", pass+1)
			return
		}
	}
	t.Fatalf("after 15 minutes: ordinary %d/5000, oversized %d/150", ordinary, oversized)
}

func TestRecoveryKeepsOriginalOrderAndSizeBudget(t *testing.T) {
	var p recordPublisher
	now := time.Now()
	var page []sessionprivacy.PublicationCandidate
	for i := range recoveryBatch + 1 {
		row := sessionprivacy.PublicationCandidate{
			UID: "a", ID: fmt.Sprint(i),
			Retrying: true, Since: now,
		}
		p.set(row, publicationHold{since: now, until: now.Add(-time.Duration(i) * time.Second), recovery: true})
		page = append(page, row)
	}
	p.nextHeavy = now.Add(2 * time.Hour)
	p.selectPage(page, now.Add(50*time.Minute))
	later := now.Add(70 * time.Minute)
	p.sweep(later)
	rows := p.selectPage(page, later)
	if len(rows) != recoveryBatch {
		t.Fatalf("recovery selected %d", len(rows))
	}
	for i, row := range rows {
		if row.ID != page[len(page)-1-i].ID {
			t.Fatal("recovery lost the original overdue order")
		}
	}
	p.sweep(later.Add(publicationForget + time.Second))
	if len(p.parked) != 0 {
		t.Fatal("stale holds were not forgotten")
	}
}
