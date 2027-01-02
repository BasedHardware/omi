package main

import (
	"net/http"
	"net/http/httptest"
	"slices"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"
	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// admitAsOldWorker admits a native recording, then removes the row the
// way a worker that predates retention rows would have left it.
func admitAsOldWorker(t *testing.T) *recordFixture {
	t.Helper()
	f := openRecordFixture(t, nil)
	f.runtime.steps = prometheus.NewCounterVec(prometheus.CounterOpts{Name: "steps"}, []string{"phase", "outcome"})
	if code := f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}); code != http.StatusOK {
		t.Fatalf("native admission = %d", code)
	}
	if _, err := f.pool.Exec(t.Context(), "DELETE FROM session_record_retention"); err != nil {
		t.Fatal(err)
	}
	if leases, err := f.store.Claim(t.Context(), session.GPU, 4, 400, time.Minute); err != nil || len(leases) != 0 {
		t.Fatalf("claimed without a row: %d %v", len(leases), err)
	}
	return f
}

func (f *recordFixture) seedPass() {
	f.t.Helper()
	f.runtime.seeder.next = time.Time{}
	if err := f.runtime.seedRetention(f.t.Context(), time.Now()); err != nil {
		f.t.Fatal(err)
	}
}

func (f *recordFixture) seeded(outcome string) int {
	f.t.Helper()
	var m dto.Metric
	if err := f.runtime.steps.WithLabelValues("retention_seed", outcome).Write(&m); err != nil {
		f.t.Fatal(err)
	}
	return int(m.GetCounter().GetValue())
}

func (f *recordFixture) markRetained(id string) {
	f.t.Helper()
	ref := f.db.Raw.Doc("users/" + f.uid + "/conversations/" + id)
	snap, err := ref.Get(f.t.Context())
	if err != nil {
		f.t.Fatal(err)
	}
	row := snap.Data()
	row["retained_without_transcription_at"] = time.Now()
	if _, err = ref.Set(f.t.Context(), row); err != nil {
		f.t.Fatal(err)
	}
}

func TestRetentionSeedCarriesOldWorkerRecordingToSummary(t *testing.T) {
	t.Parallel()
	f := admitAsOldWorker(t)
	ctx := t.Context()
	before := f.traceR.Load()
	f.seedPass()
	// The tenant fence and the conversation, as in admission.
	if reads := f.traceR.Load() - before; reads != 2 {
		t.Fatalf("seed read %d documents", reads)
	}
	if f.seeded("open") != 1 || f.count("SELECT count(*) FROM session_record_retention WHERE NOT blocked") != 1 {
		t.Fatal("no open row")
	}
	f.settle()
	for range 2 {
		if err := f.runtime.publish(ctx); err != nil {
			t.Fatal(err)
		}
	}
	if err := f.runtime.promote(ctx); err != nil || !f.state().finished || !f.summaryDue() {
		t.Fatalf("promotion: %v", err)
	}
	var calls atomic.Int64
	mock := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { calls.Add(1); w.WriteHeader(http.StatusNoContent) }))
	defer mock.Close()
	client, err := cloudtasks.NewService(ctx, option.WithEndpoint(mock.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	const handler = "https://example.org/v2/sync-jobs/run"
	f.runtime.outbox = batchfollow.SessionOutbox{Docs: f.db.Store,
		Tasks:  &batchfollow.NamedTasks{Client: client, Project: "test", Location: "region"},
		Policy: batchfollow.EnrichmentPolicy{Default: batchfollow.Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}}}
	if err := f.runtime.summarize(ctx); err != nil {
		t.Fatal(err)
	}
	if f.count("SELECT count(*) FROM sessions WHERE summary_at IS NOT NULL") != 1 || calls.Load() != 1 {
		t.Fatalf("not summarized: %d dispatches", calls.Load())
	}
	// Nothing is left: the pass reads no Firestore and writes nothing.
	r, w := f.traceR.Load(), f.traceW.Load()
	f.seedPass()
	if f.traceR.Load() != r || f.traceW.Load() != w || f.seeded("open") != 1 {
		t.Fatalf("idle pass cost %d/%d", f.traceR.Load()-r, f.traceW.Load()-w)
	}
}

func TestRetentionSeedKeepsRetainedRecordingBlocked(t *testing.T) {
	t.Parallel()
	f := admitAsOldWorker(t)
	f.markRetained("recording")
	f.seedPass()
	if f.seeded("blocked") != 1 || f.count("SELECT count(*) FROM session_record_retention WHERE blocked") != 1 {
		t.Fatal("no blocked row")
	}
	if leases, err := f.store.Claim(t.Context(), session.GPU, 4, 400, time.Minute); err != nil || len(leases) != 0 {
		t.Fatalf("claimed a retained recording: %d %v", len(leases), err)
	}
	r := f.traceR.Load()
	f.seedPass()
	if f.traceR.Load() != r || f.count("SELECT count(*) FROM session_record_retention WHERE blocked") != 1 {
		t.Fatal("a seeded recording was read again")
	}
}

// Missing and deleted conversations sort first and get no row. They do not
// hold back the next recording and are not read again on the next pass.
func TestRetentionSeedRefusesMissingAndDeletedConversations(t *testing.T) {
	t.Parallel()
	f := admitAsOldWorker(t)
	ctx := t.Context()
	if _, err := f.db.Raw.Doc("users/"+f.uid+"/conversations/deleted").Set(ctx, map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	if _, err := f.pool.Exec(ctx, `INSERT INTO sessions
            (uid,session_id,target_conversation_id,kind,capture_start_s,capture_end_s,last_chunk_at)
            VALUES ($1,'!0-missing','missing','native_record',1,2,now()),($1,'!1-deleted','deleted','native_record',1,2,now())`, f.uid); err != nil {
		t.Fatal(err)
	}
	f.seedPass()
	if f.seeded("refused") != 2 || f.seeded("open") != 1 ||
		f.count("SELECT count(*) FROM session_record_retention") != 1 ||
		f.count("SELECT count(*) FROM session_record_retention WHERE conversation_id='recording' AND NOT blocked") != 1 {
		t.Fatal("refused conversations got a row or held back the next")
	}
	r := f.traceR.Load()
	f.seedPass()
	if f.traceR.Load() != r || f.seeded("refused") != 2 {
		t.Fatalf("refused recordings read again: %d", f.traceR.Load()-r)
	}
}

func TestRetentionSeedLosesToMarker(t *testing.T) {
	t.Parallel()
	f := admitAsOldWorker(t)
	ctx := t.Context()
	snap, err := f.db.Raw.Doc("users/" + f.uid + "/conversations/recording").Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	var wg sync.WaitGroup
	var markErr, seedErr error
	operation := time.Now().UTC().Truncate(time.Microsecond)
	wg.Go(func() { markErr = f.store.RecordRetention(ctx, f.uid, "recording", operation, snap.UpdateTime, false) })
	wg.Go(func() { _, seedErr = f.store.SeedRecording(ctx, f.uid, f.sidOf(t)) })
	wg.Wait()
	if markErr != nil || seedErr != nil || f.count("SELECT count(*) FROM session_record_retention WHERE blocked") != 1 ||
		f.count("SELECT count(*) FROM session_record_retention") != 1 {
		t.Fatalf("marker lost: %v %v", markErr, seedErr)
	}
	if seed, err := f.store.SeedRecording(ctx, f.uid, f.sidOf(t)); err != nil || seed != sessionstore.SeedNone {
		t.Fatalf("seed after marker: %v %v", seed, err)
	}
}

func TestRetentionSeedConcurrentPassesCreateOneRow(t *testing.T) {
	t.Parallel()
	f := admitAsOldWorker(t)
	id := f.sidOf(t)
	seeds := make([]sessionstore.RetentionSeed, 4)
	errs := make([]error, len(seeds))
	var wg sync.WaitGroup
	for i := range seeds {
		wg.Go(func() { seeds[i], errs[i] = f.store.SeedRecording(t.Context(), f.uid, id) })
	}
	wg.Wait()
	opened := 0
	for i, seed := range seeds {
		if errs[i] != nil {
			t.Fatal(errs[i])
		}
		if seed == sessionstore.SeedOpen {
			opened++
		}
	}
	if opened != 1 || f.count("SELECT count(*) FROM session_record_retention") != 1 {
		t.Fatalf("opened %d rows", opened)
	}
}

func (f *recordFixture) sidOf(t *testing.T) string {
	t.Helper()
	var id string
	if err := f.pool.QueryRow(t.Context(), "SELECT session_id FROM sessions WHERE uid=$1 AND target_conversation_id='recording'", f.uid).Scan(&id); err != nil {
		t.Fatal(err)
	}
	return id
}

func TestRetentionSeedLosesToPurge(t *testing.T) {
	t.Parallel()
	f := admitAsOldWorker(t)
	if err := f.privacy.EnqueueConversation(t.Context(), f.uid, "recording"); err != nil {
		t.Fatal(err)
	}
	r := f.traceR.Load()
	f.seedPass()
	if f.seeded("refused") != 1 || f.traceR.Load() != r || f.count("SELECT count(*) FROM session_record_retention") != 0 {
		t.Fatal("seeded a recording whose purge was ordered first")
	}
}

// The newest recording comes first, so one that just finished does not wait
// behind an old backlog. The cursor continues with the older ones.
func TestUnseededRecordingsNewestFirst(t *testing.T) {
	t.Parallel()
	f := admitAsOldWorker(t)
	ctx := t.Context()
	if _, err := f.pool.Exec(ctx, `INSERT INTO sessions
            (uid,session_id,target_conversation_id,kind,capture_start_s,capture_end_s,last_chunk_at)
            VALUES ($1,'a-newest','c1','native_record',1,2,now()+interval '1 hour'),
             ($1,'b-tied','c2','native_record',1,2,now()-interval '1 day'),
             ($1,'c-tied','c3','native_record',1,2,now()-interval '1 day'),
             ($1,'d-done','c4','native_record',1,2,now()+interval '2 hours')`, f.uid); err != nil {
		t.Fatal(err)
	}
	if _, err := f.pool.Exec(ctx, "UPDATE sessions SET summary_at=now() WHERE session_id='d-done'"); err != nil {
		t.Fatal(err)
	}
	var got []string
	var after *sessionstore.UnseededRecording
	for {
		page, err := f.store.UnseededRecordings(ctx, after, 1)
		if err != nil {
			t.Fatal(err)
		}
		if len(page) == 0 {
			break
		}
		got = append(got, page[0].ID)
		after = &page[0]
	}
	want := []string{"a-newest", f.sidOf(t), "c-tied", "b-tied"}
	if !slices.Equal(got, want) {
		t.Fatalf("listed %v, want %v", got, want)
	}
}
