package main

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type dueBench struct {
	docstoretest.Bench
	pool   *pgxpool.Pool
	s      *sessionRuntime
	proofs int
}

func openDue(t *testing.T) *dueBench {
	t.Helper()
	h := queuetest.OpenCopy(t, sessionSchema, queuetest.Policy())
	pool, err := pgxpool.New(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	b := &dueBench{Bench: docstoretest.Open(t), pool: pool}
	b.s = &sessionRuntime{
		store: sessionstore.New(pool, h.Store), privacy: sessionprivacy.New(pool), gpu: sessionGPU{queue: h.Store},
		steps:  prometheus.NewCounterVec(prometheus.CounterOpts{Name: "steps", Help: "steps"}, []string{"step", "outcome"}),
		sealer: &recordingSealer{pushdrecord.Store{Docs: b.Store, Clock: clock.System{}, Config: pushdrecord.Config{Stage: "prod"}}},
		pods: func(context.Context) (pushdrecord.PodProof, error) {
			b.proofs++
			return pushdrecord.PodProof{At: time.Now(), Present: map[string]bool{"worker": true}}, nil
		},
	}
	b.exec(t, "INSERT INTO queue_tenants(uid) VALUES('owner')")
	b.put(t, "users/owner", map[string]any{"private_cloud_sync_enabled": true})
	return b
}

func (b *dueBench) exec(t *testing.T, sql string, args ...any) {
	t.Helper()
	if _, err := b.pool.Exec(t.Context(), sql, args...); err != nil {
		t.Fatal(err)
	}
}

func (b *dueBench) put(t *testing.T, path string, f map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), f); err != nil {
		t.Fatal(err)
	}
}

// due adds n rows named prefix-1 and so on, all due since age ago.
func (b *dueBench) due(t *testing.T, prefix, reason string, n int, age time.Duration) {
	t.Helper()
	b.exec(t, `INSERT INTO recordings(uid,span_id,origin_id,conversation_id,engine,state,reason,observed_at,deadline_at)
 SELECT 'owner',id,id,id,'go','open',$1,now(),now()-$2*interval '1 second' FROM (SELECT $3||'-'||n AS id FROM generate_series(1,$4::int) n) ids`,
		reason, age.Seconds(), prefix, n)
}

// capture stores a drained batch recording. Without audio it is a registered upload that drained
// cleanly with zero frames (record_upload_revision set, record_upload_sessions empty).
func (b *dueBench) capture(t *testing.T, id, engine string, audio bool) {
	t.Helper()
	start := time.Now().Add(-time.Hour).Truncate(time.Second)
	end := start.Add(time.Minute)
	f := map[string]any{
		"status": "in_progress", "record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true, "record_upload_revision": 1,
		"record_audio_closed": false, "record_upload_sessions": map[string]any{}, "server_batch_audio_received": audio, "has_content": audio,
		"started_at": start, "finished_at": end,
	}
	if engine != "" {
		f["record_seal_engine"] = engine
	}
	if audio {
		f["audio_files"] = []any{map[string]any{"id": "audio", "uid": "owner", "conversation_id": id,
			"chunk_spans": []any{map[string]any{"start": start.Unix(), "end": end.Unix()}}}}
	}
	b.put(t, "users/owner/conversations/"+id, f)
}

func (b *dueBench) pass(t *testing.T) {
	t.Helper()
	if err := b.s.recordingDue(t.Context()); err != nil {
		t.Fatal(err)
	}
}

func (b *dueBench) count(t *testing.T, where string) int {
	t.Helper()
	var n int
	if err := b.pool.QueryRow(t.Context(), "SELECT count(*) FROM recordings WHERE "+where).Scan(&n); err != nil {
		t.Fatal(err)
	}
	return n
}

// row checks the one recording's state, reason and wait, then makes it due again.
func (b *dueBench) row(t *testing.T, id, state, reason string, wait time.Duration) {
	t.Helper()
	var gotState, gotReason string
	var left float64
	if err := b.pool.QueryRow(t.Context(), "SELECT state,reason,extract(epoch FROM deadline_at-now()) FROM recordings WHERE span_id=$1", id).Scan(&gotState, &gotReason, &left); err != nil {
		t.Fatal(err)
	}
	if gotState != state || gotReason != reason || left > wait.Seconds() || left < wait.Seconds()-60 {
		t.Fatalf("%s is %s %q for %.0fs, want %s %q for %v", id, gotState, gotReason, left, state, reason, wait)
	}
	b.exec(t, "UPDATE recordings SET deadline_at=now()-interval '1 day' WHERE span_id=$1", id)
}

func TestRecordingDueDrainsABacklog(t *testing.T) {
	t.Parallel()
	b := openDue(t)
	const n = 40
	for i := range n {
		b.capture(t, fmt.Sprintf("go-%d", i+1), "go", false)
	}
	b.due(t, "go", "", n, time.Minute)
	b.pass(t)
	if got := b.count(t, "state='no_audio' AND deadline_at IS NULL AND reason=''"); got != n {
		t.Fatalf("settled %d of %d", got, n)
	}
	if b.proofs != 1 {
		t.Fatalf("listed the pods %d times", b.proofs)
	}
	snap, err := b.Raw.Doc("users/owner/conversations/go-1").Get(t.Context())
	if err != nil || snap.Data()["status"] != "completed" || snap.Data()["has_content"] != false || snap.Data()["record_transcription_empty"] != true {
		t.Fatalf("not sealed: %v", err)
	}
}

func TestRecordingDueBoundsOnePass(t *testing.T) {
	t.Parallel()
	b := openDue(t)
	const most = maxRecordingDueBatches * sessionstore.RecordingClaimLimit
	b.due(t, "gone", "", most+5, time.Minute)
	b.pass(t)
	if got := b.count(t, "reason='missing_15m'"); got != most {
		t.Fatalf("one pass took %d rows, want %d", got, most)
	}
}

func TestRecordingDueStopsClaiming(t *testing.T) {
	t.Parallel()
	for name, pods := range map[string]func(context.CancelFunc) (pushdrecord.PodProof, error){
		"no pod proof": func(context.CancelFunc) (pushdrecord.PodProof, error) {
			return pushdrecord.PodProof{}, errPodProof
		},
		"shutdown": func(stop context.CancelFunc) (pushdrecord.PodProof, error) {
			stop()
			return pushdrecord.PodProof{At: time.Now(), Present: map[string]bool{"worker": true}}, nil
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			b := openDue(t)
			b.due(t, "go", "", 40, time.Minute)
			ctx, stop := context.WithCancel(t.Context())
			defer stop()
			b.s.pods = func(context.Context) (pushdrecord.PodProof, error) { return pods(stop) }
			if err := b.s.recordingDue(ctx); !errors.Is(err, errPodProof) && !errors.Is(err, context.Canceled) {
				t.Fatalf("pass returned %v", err)
			}
			if got := b.count(t, "deadline_at>now()"); got != sessionstore.RecordingClaimLimit {
				t.Fatalf("parked %d rows", got)
			}
			if got := b.count(t, "reason<>'' OR state<>'open'"); got != 0 {
				t.Fatalf("changed %d rows", got)
			}
		})
	}
}

func TestRecordingDueDeferredRowsNeverStarveActiveOnes(t *testing.T) {
	t.Parallel()
	b := openDue(t)
	b.capture(t, "python-1", "", true)
	b.due(t, "python", "", 1, time.Hour)
	b.pass(t)
	b.row(t, "python-1", "open", "not_go_owner", 24*time.Hour)

	// More overdue deferred rows than one pass can take, all older than the new recording.
	b.due(t, "old", "held_6h", maxRecordingDueBatches*sessionstore.RecordingClaimLimit+20, 48*time.Hour)
	b.capture(t, "fresh-1", "go", false)
	b.due(t, "fresh", "", 1, time.Second)
	b.pass(t)
	if b.count(t, "span_id='fresh-1' AND state='no_audio' AND deadline_at IS NULL") != 1 {
		t.Fatal("deferred rows starved a new recording")
	}
}

func TestRecordingDueBlockedAccountBacksOffThenSeals(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		path       string
		on, off    map[string]any
		sqlOn, sql string
	}{
		"cloud sync off": {path: "users/owner", on: map[string]any{"private_cloud_sync_enabled": false}, off: map[string]any{"private_cloud_sync_enabled": true}},
		"legal hold":     {path: "legal_holds/owner", on: map[string]any{"active": true}, off: map[string]any{"active": false}},
		// The privacy refresh usually reaches Postgres before this loop reads Firestore.
		"refused owner": {
			sqlOn: "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES('owner',now(),1,'test',true,false)",
			sql:   "UPDATE session_owner_privacy SET refused=false",
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			b := openDue(t)
			b.capture(t, "go-1", "go", true)
			b.due(t, "go", "", 1, time.Minute)
			set := func(f map[string]any, sql string) {
				if sql != "" {
					b.exec(t, sql)
					return
				}
				b.put(t, c.path, f)
			}
			set(c.on, c.sqlOn)
			for _, step := range []struct {
				reason string
				wait   time.Duration
			}{{"held_15m", 15 * time.Minute}, {"held_1h", time.Hour}, {"held_6h", 6 * time.Hour}, {"held_6h", 6 * time.Hour}} {
				b.pass(t)
				b.row(t, "go-1", "open", step.reason, step.wait)
			}
			set(c.off, c.sql)
			b.pass(t)
			b.row(t, "go-1", "sealed", "", 5*time.Minute)
		})
	}
}

// A refusal stops sealing. It must not stop a deletion from ending the row.
func TestRecordingDueRefusedOwner(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		marker, account map[string]any
		want            string
	}{
		"deleted conversation": {map[string]any{"delete_scope": "conversation"}, nil, "state='erased' AND deadline_at IS NULL AND reason=''"},
		"not by its owner":     {map[string]any{"delete_scope": "not_by_person"}, nil, "state='open' AND reason='held_15m'"},
		"no deletion":          {nil, nil, "state='open' AND reason='held_15m'"},
		"deleting account":     {nil, map[string]any{"wipe_status": "pending"}, "state='open' AND reason='held_15m'"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			b := openDue(t)
			b.capture(t, "go-1", "go", true)
			b.due(t, "go", "", 1, time.Minute)
			if c.marker != nil {
				b.put(t, "users/owner/deleted_conversations/go-1", c.marker)
			}
			if c.account != nil {
				b.Mark(t, "owner", c.account)
			}
			b.exec(t, "INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES('owner',now(),1,'test',true,false)")
			ref := b.Raw.Doc("users/owner/conversations/go-1")
			before, err := ref.Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			// Any read of the recording itself fails the pass.
			b.s.sealer.Docs = b.Refusing(t, codes.PermissionDenied, "users/owner/conversations/go-1")
			b.pass(t)
			if b.count(t, c.want) != 1 {
				t.Fatalf("row is not %s", c.want)
			}
			if after, err := ref.Get(t.Context()); err != nil || !after.UpdateTime.Equal(before.UpdateTime) {
				t.Fatalf("wrote to a refused recording: %v", err)
			}
		})
	}
}

// A hold that turns into an active recording is an active row again.
func TestRecordingDueLiveRowReturnsToTheFront(t *testing.T) {
	t.Parallel()
	b := openDue(t)
	b.put(t, "users/owner/conversations/go-1", map[string]any{
		"status": "in_progress", "record_seal_engine": "go", "started_at": time.Now().Add(-time.Minute), "finished_at": time.Now(),
	})
	b.due(t, "go", "held_1h", 1, time.Minute)
	b.pass(t)
	b.row(t, "go-1", "open", "", 5*time.Minute)
}

func TestDueBackoff(t *testing.T) {
	t.Parallel()
	type step struct {
		delay  time.Duration
		reason string
	}
	for _, c := range []struct {
		due    pushdrecord.DueOutcome
		reason string
		want   step
	}{
		{pushdrecord.DueOutcome{Outcome: "held", NotGoOwner: true}, "held_1h", step{24 * time.Hour, "not_go_owner"}},
		{pushdrecord.DueOutcome{Outcome: "held"}, "missing_1h", step{15 * time.Minute, "held_15m"}},
		{pushdrecord.DueOutcome{Outcome: "missing"}, "", step{15 * time.Minute, "missing_15m"}},
		{pushdrecord.DueOutcome{Outcome: "missing"}, "missing_15m", step{time.Hour, "missing_1h"}},
		{pushdrecord.DueOutcome{Outcome: "missing"}, "missing_1h", step{6 * time.Hour, "missing_6h"}},
		{pushdrecord.DueOutcome{Outcome: "missing"}, "missing_6h", step{6 * time.Hour, "missing_6h"}},
		{pushdrecord.DueOutcome{Outcome: "partial"}, "", step{6 * time.Hour, "partial"}},
		{pushdrecord.DueOutcome{Outcome: "waiting"}, "held_6h", step{5 * time.Minute, ""}},
		{pushdrecord.DueOutcome{Outcome: "chase"}, "held_6h", step{5 * time.Minute, ""}},
	} {
		if delay, reason := dueBackoff(c.due, c.reason); (step{delay, reason}) != c.want {
			t.Errorf("%+v after %q: %v %q", c.due, c.reason, delay, reason)
		}
	}
}

func TestRecordingDueOverdueGaugesLeaderOnly(t *testing.T) {
	t.Parallel()
	b := openDue(t)
	now := time.Date(2027, 1, 2, 18, 0, 0, 0, time.UTC)
	b.exec(t, `INSERT INTO recordings(uid,span_id,origin_id,conversation_id,engine,state,reason,observed_at,deadline_at) VALUES
 ('owner','a1','a1','a1','go','open','',$1,$2),
 ('owner','a2','a2','a2','go','sealed','',$1,$3),
 ('owner','def','def','def','go','open','held_6h',$1,$4),
 ('owner','fut','fut','fut','go','open','',$1,$5),
 ('owner','py','py','py','python','open','',$1,$4)`,
		now, now.Add(-120*time.Second), now.Add(-420*time.Second), now.Add(-2*time.Hour), now.Add(5*time.Minute))
	dsn := b.pool.Config().ConnString()
	lead, other := newAgeCollector(b.s.store, &leader{dsn: dsn}, 3), newAgeCollector(b.s.store, &leader{dsn: dsn}, 3)
	defer lead.leader.Close(t.Context())
	defer other.leader.Close(t.Context())
	lead.now = func() time.Time { return now }
	other.now = func() time.Time { return now }
	for _, c := range []*ageCollector{lead, other} {
		if err := c.refreshRecordingDue(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	scrapeSample := func(c *ageCollector) string {
		r := prometheus.NewRegistry()
		r.MustRegister(c)
		return scrape(t, metricsHandler(r))
	}
	if got := scrapeSample(other); strings.Contains(got, "omi_go_batch_recordings_active_overdue") {
		t.Fatalf("follower emitted recording overdue gauges:\n%s", got)
	}
	body := scrapeSample(lead)
	for _, want := range []string{
		"omi_go_batch_recordings_active_overdue 2\n",
		"omi_go_batch_recordings_active_overdue_oldest_seconds 420\n",
	} {
		if !strings.Contains(body, want) {
			t.Fatalf("missing %q in:\n%s", want, body)
		}
	}
	now = now.Add(ageFresh + time.Second)
	if stale := scrapeSample(lead); strings.Contains(stale, "omi_go_batch_recordings_active_overdue") {
		t.Fatalf("stale leader still emitted recording overdue gauges:\n%s", stale)
	}
	// Losing leadership clears the cached sample so reacquiring later cannot expose stale values.
	lead.leader.Close(t.Context())
	if err := other.refreshRecordingDue(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := lead.refreshRecordingDue(t.Context()); err != nil {
		t.Fatal(err)
	}
	lead.mu.Lock()
	cleared := lead.recordingDue.observed.IsZero()
	lead.mu.Unlock()
	if !cleared {
		t.Fatal("lost leadership did not clear recording-due sample")
	}
}
