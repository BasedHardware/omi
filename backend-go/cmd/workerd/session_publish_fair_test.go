package main

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A failed write must not pin every slot on the next pass. Use real Postgres
// publication of drained sessions so no vendor or document write is involved.
func TestPublishPassProtectsFreshAndRetriesAfterFailure(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	ctx := t.Context()
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('a'), ('b'), ('z');
		INSERT INTO sessions(uid, session_id, capture_start_s, capture_end_s, last_chunk_at)
			SELECT 'a', i::text, 1, 2, now()-interval '1 day' + i*interval '1 second'
			FROM generate_series(1,64) i;
		INSERT INTO sessions(uid, session_id, capture_start_s, capture_end_s, last_chunk_at)
			VALUES ('b','quiet',1,2,now()-interval '1 hour');
		INSERT INTO sessions(uid, session_id, capture_start_s, capture_end_s)
			SELECT 'z',i::text,EXTRACT(EPOCH FROM now())-5,EXTRACT(EPOCH FROM now())-1
			FROM generate_series(1,64) i;
		CREATE FUNCTION fail_publication() RETURNS trigger LANGUAGE plpgsql AS $$
		BEGIN
			IF NEW.uid='a' THEN RAISE EXCEPTION 'unavailable'; END IF;
			RETURN NEW;
		END $$;
		CREATE TRIGGER fail_publication BEFORE UPDATE OF empty_at ON sessions
			FOR EACH ROW EXECUTE FUNCTION fail_publication();
	`); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{publicationSchedule: newPublicationSchedule(prometheus.NewRegistry())}}
	if err := s.publish(ctx); err == nil {
		t.Fatal("failed writes must remain visible")
	}
	checkSessionFailures(t, s.records.failures.WithLabelValues("rejected"), 15)
	if got := b.count("SELECT count(*) FROM sessions WHERE uid='z' AND empty_at IS NOT NULL"); got != 16 {
		t.Fatalf("fresh publications = %d, want 16", got)
	}
	if b.count("SELECT count(*) FROM sessions WHERE uid='b' AND empty_at IS NOT NULL") != 1 {
		t.Fatal("quiet catch-up owner was starved")
	}
	if len(s.records.parked) != 15 {
		t.Fatalf("deferred failures = %d, want 15", len(s.records.parked))
	}
	if _, err := b.pool.Exec(ctx, "DROP TRIGGER fail_publication ON sessions"); err != nil {
		t.Fatal(err)
	}
	if err := s.publish(ctx); err != nil {
		t.Fatal(err)
	}
	for target := range s.records.parked {
		var pending bool
		if err := b.pool.QueryRow(ctx, "SELECT empty_at IS NULL FROM sessions WHERE uid=$1 AND session_id=$2", target.UID, target.ID).Scan(&pending); err != nil || !pending {
			t.Fatalf("retried a deferred session early: %v", err)
		}
	}
	if got := b.count("SELECT count(*) FROM sessions WHERE uid='a' AND empty_at IS NOT NULL"); got != 16 {
		t.Fatalf("recovered owner's other publications = %d, want 16", got)
	}
}

func TestPublishRotatesOwnersAndBorrowsVacancies(t *testing.T) {
	t.Parallel()
	now := time.Now()
	p := recordPublisher{publicationSchedule: newPublicationSchedule(prometheus.NewRegistry())}
	var page []sessionprivacy.PublicationCandidate
	for i := range 80 {
		page = append(page, sessionprivacy.PublicationCandidate{
			UID: fmt.Sprintf("owner-%03d", i), ID: "one",
			Fresh: true, Since: now,
		})
	}
	for i := range 100 {
		page = append(page, sessionprivacy.PublicationCandidate{
			UID: "owner-000", ID: fmt.Sprint(i),
			Fresh: true, Since: now,
		})
	}
	seen := map[string]bool{}
	for range 3 {
		batch := p.selectPage(page, now)
		if len(batch) != 32 {
			t.Fatalf("selected %d attempts with idle catch-up lane", len(batch))
		}
		round := map[string]bool{}
		for _, row := range batch {
			if round[row.UID] {
				t.Fatal("scheduled owner twice while another was waiting")
			}
			round[row.UID] = true
			seen[row.UID] = true
		}
	}
	if len(seen) != 80 {
		t.Fatalf("only %d of 80 owners had a turn", len(seen))
	}
}

func TestPublishWalkReachesQuietOwnerDuringFreshIngest(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	ctx := t.Context()
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('a'),('b'),('z');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
			SELECT 'a',i::text,1,2,now()-interval '2 days' FROM generate_series(1,512) i;
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
			VALUES ('b','quiet',1,2,now()-interval '1 day');
		CREATE FUNCTION fail_prefix() RETURNS trigger LANGUAGE plpgsql AS $$
		BEGIN
			IF NEW.uid='a' THEN RAISE EXCEPTION 'unavailable'; END IF;
			RETURN NEW;
		END $$;
		CREATE TRIGGER fail_prefix BEFORE UPDATE OF empty_at ON sessions
			FOR EACH ROW EXECUTE FUNCTION fail_prefix();
	`); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	for pass := range 5 {
		if _, err := b.pool.Exec(ctx, `
			INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
				SELECT 'z',($1::int*128+i)::text,EXTRACT(EPOCH FROM now())-10,EXTRACT(EPOCH FROM now())-5
				FROM generate_series(1,128) i`, pass); err != nil {
			t.Fatal(err)
		}
		if err := s.publish(ctx); pass < 4 && err == nil {
			t.Fatal("lost failure from blocked prefix")
		}
		if got := b.count("SELECT count(*) FROM sessions WHERE uid='z' AND empty_at IS NOT NULL"); got < 16*(pass+1) {
			t.Fatalf("fresh progress = %d after %d passes", got, pass+1)
		}
	}
	if b.count("SELECT count(*) FROM sessions WHERE uid='b' AND empty_at IS NOT NULL") != 1 {
		t.Fatal("quiet owner never published")
	}
}

func TestPublishHandbackWaitsForSelectedRevision(t *testing.T) {
	f := openRecordFixture(t, nil)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("admission = %d", code)
	}
	f.settle()
	if err := f.runtime.publish(ctx); err != nil {
		t.Fatal(err)
	}
	before := f.state()
	// Another replica is publishing the revision. This one must not wait for it,
	// count a failure or let the handback pass.
	err := f.queue.Tenant(ctx, f.uid, func(sc *queue.Scope) error {
		return sc.Subject(ctx, "session.publish", f.sid, func() error {
			if err := f.runtime.publish(ctx); err != nil || len(f.runtime.records.parked) != 0 || !f.state().dirty {
				return fmt.Errorf("busy session: held=%d: %w", len(f.runtime.records.parked), err)
			}
			drained, err := f.store.SealEpoch(ctx, f.uid, 1)
			if err == nil && drained {
				return fmt.Errorf("handback passed a selected but unpublished revision")
			}
			return err
		})
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := f.runtime.publish(ctx); err != nil {
		t.Fatal(err)
	}
	if after := f.state(); after.dirty || after.flushed != before.revision || after.revision != before.revision {
		t.Fatalf("publication did not acknowledge the selected revision: %+v", after)
	}
	if err := f.runtime.publish(ctx); err != nil || f.ops["record/write"] != 1 {
		t.Fatalf("replay wrote the revision twice: %v", err)
	}
}

func TestPublishBoundsConcurrentSubjects(t *testing.T) {
	b := openRecordBench(t, true)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	if _, err := b.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('a');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
			SELECT 'a', i::text,1,2 FROM generate_series(1,40) i`); err != nil {
		t.Fatal(err)
	}
	// CI can have exactly four pool connections. Keep both the test lock
	// and its observer off that pool so all four workers can reach the lock.
	observer, err := pgx.ConnectConfig(ctx, b.pool.Config().ConnConfig)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if closeErr := observer.Close(t.Context()); closeErr != nil {
			t.Error(closeErr)
		}
	}()
	tx, err := observer.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(ctx, "LOCK TABLE sessions IN SHARE MODE"); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	result := make(chan error, 1)
	go func() { result <- s.publish(ctx) }()
	var blocked int
	for blocked < 4 && ctx.Err() == nil {
		err = tx.QueryRow(ctx, `SELECT count(*) FROM pg_locks WHERE relation='sessions'::regclass
			AND database=(SELECT oid FROM pg_database WHERE datname=current_database()) AND NOT granted
			AND mode='RowExclusiveLock'`).Scan(&blocked)
		if err != nil {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	if rollbackErr := tx.Rollback(t.Context()); rollbackErr != nil {
		t.Fatal(rollbackErr)
	}
	if publishErr := <-result; publishErr != nil || err != nil || blocked != 4 {
		t.Fatalf("blocked=%d, query=%v, publish=%v", blocked, err, publishErr)
	}
	if got := b.count("SELECT count(*) FROM sessions WHERE empty_at IS NOT NULL"); got != 32 {
		t.Fatalf("attempts = %d", got)
	}
}

func TestPublishSlowPoisonDoesNotStarveSameOwner(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	ctx := t.Context()
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('same');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at,dirty_since,last_result_at,revision,record_ranges,kind)
			SELECT 'same',i::text,1,2,t,t,t,1,'[1]'::jsonb,'wal'
			FROM generate_series(1,256) i, LATERAL (SELECT now()-i*interval '1 minute' AS t) times;
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
			VALUES ('same','z-healthy',1,2);
	`); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	now := time.Now()
	owed, _, err := b.store.UnpublishedSessions(ctx, now)
	if err != nil || owed < 190 {
		t.Fatalf("overdue poison = %d: %v", owed, err)
	}
	for range 12 {
		// Even a late tick after all retry deadlines must progress past poison.
		expireHolds(s.records)
		if err := s.publish(ctx); err == nil {
			t.Fatal("expected malformed record evidence to fail publication")
		}
		// Held sessions stay on the custody gauge until their text is published.
		if create, _, err := b.store.UnpublishedSessions(ctx, now); err != nil || create != owed {
			t.Fatalf("unpublished sessions = %d, want %d: %v", create, owed, err)
		}
		if b.count("SELECT count(*) FROM sessions WHERE session_id='z-healthy' AND empty_at IS NOT NULL") == 1 {
			return
		}
	}
	t.Fatal("the same owner's valid session never got a turn")
}

func TestPublicationEraseRaceKeepsPeerAndRefusesStaleReplay(t *testing.T) {
	b := openRecordBench(t, true)
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	if _, err := b.pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('a'),('b');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s) VALUES('a','s',1,2),('b','s',1,2)`); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	erase := make(chan error, 1)
	err := b.queue.Tenant(ctx, "a", func(sc *queue.Scope) error {
		return sc.Subject(ctx, "session.publish", "s", func() error {
			if err := s.publish(ctx); err != nil {
				return err
			}
			if err := b.privacy.EnqueueConversation(ctx, "a", "s"); err != nil {
				return err
			}
			go func() { erase <- b.queue.EraseQueue(ctx, "a") }()
			for {
				var blocked bool
				if err := b.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM pg_stat_activity WHERE datname=current_database()
					AND query='SELECT queue_erase_tenant($1)' AND wait_event='advisory')`).Scan(&blocked); err != nil {
					return err
				}
				if blocked {
					return nil
				}
				time.Sleep(5 * time.Millisecond)
			}
		})
	})
	if err != nil {
		t.Fatal(err)
	}
	if err := <-erase; err != nil {
		t.Fatal(err)
	}
	if b.count("SELECT count(*) FROM sessions WHERE uid='a'") != 0 || b.count("SELECT count(*) FROM sessions WHERE uid='b' AND empty_at IS NOT NULL") != 1 {
		t.Fatal("owner erase crossed over or did not complete")
	}
	restarted := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	if err := restarted.publishOne(ctx, sessionprivacy.PublicationTarget{UID: "a", ID: "s"}, time.Now()); !errors.Is(err, queue.ErrErased) {
		t.Fatalf("stale replay = %v", err)
	}
}

func TestPublishRetiresDrainedOutsideRecentWindow(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	ctx := t.Context()
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('archive'),('new'),('quiet');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed,summary_at,conversation_id)
			SELECT 'archive', i::text,1,2,1,1,now(),i::text FROM generate_series(1,2048) i;
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
			VALUES ('quiet','failed',1,2,now()-interval '1 day');
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state)
			VALUES ('quiet','key','failed',1,2,'failed');
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s)
			SELECT 'new',i::text,1,2 FROM generate_series(1,256) i;
	`); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	if err := s.publish(ctx); err != nil {
		t.Fatal(err)
	}
	drained, err := b.store.SealEpoch(ctx, "quiet", 1)
	if err != nil || !drained {
		t.Fatalf("withdrawn upload still blocking handback: %v %v", drained, err)
	}
}

func TestPublishRevisitsLateDrainUnderContinuousIntake(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	ctx := t.Context()
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('archive'),('new'),('quiet');
		UPDATE queue_tenants SET entitlement_check_at=now() WHERE uid='quiet';
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,flushed,summary_at,conversation_id)
			SELECT 'archive', i::text,1,2,1,1,now(),i::text FROM generate_series(1,2048) i;
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
			VALUES ('quiet','late',1,2,now()-interval '1 day');
		INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,route)
			VALUES ('quiet','key','late',1,2,'pending','gpu');
	`); err != nil {
		t.Fatal(err)
	}
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	for pass := range 6 {
		if _, err := b.pool.Exec(ctx, `INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,last_chunk_at)
				SELECT 'new',($1::int*128+i)::text,1,2,now()-(128-i)*interval '1 microsecond'
				FROM generate_series(1,128) i`, pass); err != nil {
			t.Fatal(err)
		}
		if err := s.publish(ctx); err != nil {
			t.Fatal(err)
		}
		if pass == 0 {
			if _, err := b.pool.Exec(ctx, "UPDATE session_chunks SET state='failed' WHERE uid='quiet'"); err != nil {
				t.Fatal(err)
			}
		}
		if b.count("SELECT count(*) FROM sessions WHERE uid='quiet' AND empty_at IS NOT NULL") == 1 {
			return
		}
	}
	t.Fatal("late drain stranded behind an unbounded stream of newer intake")
}

func TestShutdownLetsTheFirstCreateFinish(t *testing.T) {
	t.Parallel()
	f, wire := closedUpload(t, true)
	if code := f.post(f.uid, wire); code != http.StatusOK {
		t.Fatalf("admit: %d", code)
	}
	f.settle()
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	// The signal arrives while the Firestore transaction is open.
	f.runtime.records.writer.Count = func(path, _ string, _ int) {
		if path == "initialize" {
			cancel()
		}
	}
	target := sessionprivacy.PublicationTarget{UID: f.uid, ID: f.sid}
	if err := f.runtime.publishOne(ctx, target, time.Now()); err != nil || ctx.Err() == nil {
		t.Fatalf("publish across shutdown: %v", err)
	}
	if f.count("SELECT count(*) FROM sessions WHERE conversation_id=session_id") != 1 || !f.db.Exists(t, "users/"+f.uid+"/conversations/"+f.sid) {
		t.Fatal("shutdown cut the first create off")
	}
}

func TestUnpublishedSessionsGauge(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	if _, err := b.pool.Exec(t.Context(), `INSERT INTO queue_tenants(uid) VALUES ('a'),('refused');
		INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('refused',now(),1,'',true,false);
		INSERT INTO sessions(uid,session_id,capture_start_s,capture_end_s,revision,dirty_since,conversation_id,deleted_at) VALUES
			('a','stuck',1,2,1,now()-interval '2 hours',NULL,NULL),
			('a','young',1,2,1,now()-interval '5 minutes',NULL,NULL),
			('a','behind',1,2,1,now()-interval '2 hours','c',NULL),
			('a','deleted',1,2,1,now()-interval '2 hours',NULL,now()),
			('a','purging',1,2,1,now()-interval '2 hours',NULL,NULL),
			('refused','stuck',1,2,1,now()-interval '2 hours',NULL,NULL);
		INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('a','purging')`); err != nil {
		t.Fatal(err)
	}
	registry := prometheus.NewRegistry()
	l := &leader{dsn: b.pool.Config().ConnString()}
	t.Cleanup(func() { l.Close(t.Context()) })
	ages := newAgeCollector(b.store, l, 3)
	registry.MustRegister(ages.unpublished)
	if err := ages.refreshUnpublished(t.Context()); err != nil {
		t.Fatal(err)
	}
	body := scrape(t, metricsHandler(registry))
	for _, step := range []string{"create", "update"} {
		if !strings.Contains(body, `omi_go_batch_unpublished_sessions_over_1h{step="`+step+`"} 1`) {
			t.Errorf("%s gauge missing or wrong:\n%s", step, body)
		}
	}
}

// Keep the dirty rows out of both intake windows and beyond the key walk.
func TestPublishWalksPastParkedDirtyPage(t *testing.T) {
	t.Parallel()
	b := openRecordBench(t, true)
	ctx := t.Context()
	if _, err := b.pool.Exec(ctx, `
		INSERT INTO queue_tenants(uid) VALUES ('a'),('z');
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed)
			SELECT 'a',i::text,i::text,1,2,1,1 FROM generate_series(1,4096) i;
		INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,dirty_since,last_result_at,summary_at)
			SELECT 'z',i::text,i::text,1,2,1,now()-interval '1 hour'+i*interval '1 second',now(),now()
			FROM generate_series(1,129) i;
		ANALYZE sessions;
	`); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	var p recordPublisher
	for i := 1; i <= 128; i++ {
		p.park(sessionprivacy.PublicationCandidate{UID: "z", ID: fmt.Sprint(i)}, now)
	}
	for pass := range 2 {
		page, next, err := b.privacy.PublicationPage(ctx, now, p.cursor)
		if err != nil {
			t.Fatal(err)
		}
		selected := p.selectPage(page, now)
		p.advance(page, selected, next)
		if pass == 0 && (len(page) != 128 || len(selected) != 0) {
			t.Fatal("expected only parked sessions on the first dirty page")
		}
		if pass == 0 {
			canceled, cancel := context.WithCancel(ctx)
			cancel()
			s := sessionRuntime{privacy: b.privacy, records: &p}
			if err := s.publish(canceled); !errors.Is(err, context.Canceled) || p.cursor != next {
				t.Fatalf("canceled pass changed the cursor or lost its error: %v", err)
			}
		}
		if pass == 1 && (len(selected) != 1 || selected[0].ID != "129") {
			t.Fatal("second pass did not reach the next dirty session")
		}
	}
}
