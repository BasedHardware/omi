package main

import (
	"context"
	"fmt"
	"net/http"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A failed write must not pin every slot on the next pass. Use real Postgres
// publication of drained sessions so no vendor or document write is involved.
func TestPublishPassProtectsFreshAndRetriesAfterFailure(t *testing.T) {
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
	s := sessionRuntime{privacy: b.privacy, store: b.store, gpu: sessionGPU{queue: b.queue}, records: &recordPublisher{}}
	if err := s.publish(ctx); err == nil {
		t.Fatal("failed writes must remain visible")
	}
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
	result := make(chan error, 1)
	err := f.queue.Tenant(ctx, f.uid, func(sc *queue.Scope) error {
		return sc.Subject(ctx, "session.publish", f.sid, func() error {
			go func() { result <- f.runtime.publish(ctx) }()
			for {
				var waiting bool
				if err := f.pool.QueryRow(ctx, `SELECT EXISTS(SELECT FROM pg_locks WHERE locktype='advisory' AND NOT granted
					AND database=(SELECT oid FROM pg_database WHERE datname=current_database()))`).Scan(&waiting); err != nil {
					return err
				}
				if waiting {
					break
				}
				time.Sleep(5 * time.Millisecond)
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
	if err := <-result; err != nil {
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
	tx, err := b.pool.Begin(ctx)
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
		err = b.pool.QueryRow(ctx, `SELECT count(*) FROM pg_locks WHERE relation='sessions'::regclass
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
