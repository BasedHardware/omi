package sessionstore

import (
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type coverFixture struct {
	*Store
	t      *testing.T
	bucket *stagingBucket
}

// stagingBucket has every copy at the generation its row names, unless a test
// deletes it (zero) or replaces it (another generation).
type stagingBucket struct {
	mu      sync.Mutex
	changed map[session.IdempotencyKey]int64
	held    bool
	fail    error
	during  func()
	lookups int
}

func (b *stagingBucket) Stored(_ context.Context, _ queue.Admitting, chunks []session.Chunk) ([]session.StoredCopy, error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.lookups += len(chunks)
	if b.during != nil {
		b.during()
	}
	stored := make([]session.StoredCopy, len(chunks))
	for i, c := range chunks {
		generation, changed := b.changed[c.Key]
		stored[i] = session.StoredCopy{Found: !changed || generation == c.Object.Generation, Held: b.held}
	}
	return stored, b.fail
}

func clipKey(start float64) session.IdempotencyKey {
	return session.Key("owner", start, sha256.Sum256([]byte("clip")))
}

func newCoverFixture(t *testing.T) coverFixture {
	t.Helper()
	s, _ := testStore(t)
	raw, err := os.ReadFile("../sessionprivacy/migrations/005_refused_staging.sql")
	if err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(t.Context(), string(raw)); err != nil {
		t.Fatal(err)
	}
	b := docstoretest.Open(t)
	for _, uid := range []string{"owner", "neighbour"} {
		if _, err := b.Raw.Doc("users/"+uid).Set(t.Context(), map[string]any{}); err != nil {
			t.Fatal(err)
		}
	}
	s.Plans = &PlanReader{Docs: b.Store, Clock: clock.Fixed{T: time.Date(2026, 12, 22, 15, 0, 0, 0, time.UTC)}}
	bucket := &stagingBucket{changed: map[session.IdempotencyKey]int64{}}
	s.Copies = bucket
	return coverFixture{Store: s, t: t, bucket: bucket}
}

func (f coverFixture) exec(query string, args ...any) {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), query, args...); err != nil {
		f.t.Fatal(err)
	}
}

func (f coverFixture) one(query string) (n float64) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), query).Scan(&n); err != nil {
		f.t.Fatal(err)
	}
	return n
}

func (f coverFixture) release(key string, claim session.AllowanceClaim, dryRun bool) PaidRelease {
	f.t.Helper()
	claim.Period = "2026-12"
	got, err := f.ReleasePaid(f.t.Context(), "owner", key, &claim, dryRun)
	if err != nil {
		f.t.Fatal(err)
	}
	return got
}

func (f coverFixture) due() []string {
	f.t.Helper()
	owners, next, err := f.CoverDue(f.t.Context(), "", 10)
	if err != nil || next != "" {
		f.t.Fatal(next, err)
	}
	slices.SortFunc(owners, func(a, b CoverDueOwner) int { return cmp.Compare(a.Oldest, b.Oldest) })
	var names []string
	for _, owner := range owners {
		names = append(names, owner.UID)
	}
	return names
}

// expire runs out the hold of the owner's recording at 1000 s and lets the worker's own claim fail it.
func (f coverFixture) expire(uid string) {
	f.t.Helper()
	f.expireThrough(uid, 1000)
}

func (f coverFixture) expireThrough(uid string, last float64) {
	f.t.Helper()
	f.exec(`UPDATE session_chunks SET allowance_deadline=statement_timestamp()-interval '1 hour' WHERE state='pending' AND uid=$1 AND capture_start_s<=$2`, uid, last)
	if leases, err := f.Claim(f.t.Context(), session.GPU, 1, 120, time.Minute); err != nil || len(leases) != 0 {
		f.t.Fatalf("claimed held audio: %+v %v", leases, err)
	}
}

func (f coverFixture) transcribe(speech float64) int {
	f.t.Helper()
	f.exec(`UPDATE session_chunks SET ready_at=statement_timestamp() WHERE state='pending' AND ready_at<'infinity' AND allowance_deadline IS NULL`)
	n := 0
	for {
		leases, err := f.Claim(f.t.Context(), session.GPU, 5, 120, time.Minute)
		if err != nil {
			f.t.Fatal(err)
		}
		if len(leases) == 0 {
			return n
		}
		n += len(leases)
		if err := f.queue.Tenant(f.t.Context(), leases[0].Chunk.UID, func(sc *queue.Scope) error {
			for _, held := range leases {
				if granted, err := f.Authorize(f.t.Context(), sc.Admitting(), held.Chunk.Key, held.Reservation()); err != nil || !granted {
					f.t.Fatalf("grant: %t %v", granted, err)
				}
				if _, err := f.Settle(f.t.Context(), sc.Admitting(), held.Chunk.Key, held.Reservation(),
					session.Result{Payload: json.RawMessage(`{"words":[]}`), SpeechSeconds: speech, Paid: true}); err != nil {
					return err
				}
			}
			return nil
		}); err != nil {
			f.t.Fatal(err)
		}
	}
}

var fullCover = session.AllowanceClaim{Funded: true}

const (
	monthlyReserved  = `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations WHERE request_key LIKE 'monthly:%'`
	ownerSpeechTotal = `SELECT COALESCE(sum(speech_seconds),0) FROM owner_usage WHERE uid='owner'`
)

func TestCoveredReleaseReopensExpiredAudioOnce(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	admitRecording(t, f.Store, "neighbour", 1000, 40)
	f.expire("owner")
	f.expire("neighbour")
	f.exec(`UPDATE sessions SET empty_at=clock_timestamp() WHERE uid='owner' AND capture_start_s=1000`)
	want := PaidRelease{State: "processing", Chunks: 3, Seconds: 120, Reopened: 1}
	if got := f.release("payment", fullCover, true); got != want {
		t.Fatalf("dry run = %+v", got)
	}
	if held := f.one(`SELECT count(*) FROM session_chunks WHERE uid='owner' AND allowance_deadline IS NOT NULL`); held != 3 {
		t.Fatalf("a dry run released %v", 3-held)
	}
	if got := f.release("payment", fullCover, false); got != want {
		t.Fatalf("release = %+v", got)
	}
	leases, err := f.Claim(t.Context(), session.GPU, 5, 120, time.Minute)
	if err != nil || len(leases) != 1 || leases[0].Chunk.CaptureStart != 1000 || leases[0].Chunk.UID != "owner" || leases[0].Attempt != 1 {
		t.Fatalf("expired chunk was not claimable first: %+v %v", leases, err)
	}
	if closed := f.one(`SELECT count(*) FROM sessions WHERE uid='owner' AND empty_at IS NOT NULL`); closed != 0 {
		t.Fatalf("sessions still closed as empty = %v", closed)
	}
	if got := f.release("payment", fullCover, false); got != (PaidRelease{State: "processing"}) {
		t.Fatalf("same key = %+v", got)
	}
	if got := f.release("later", fullCover, false); got != (PaidRelease{State: "none"}) {
		t.Fatalf("later key = %+v", got)
	}
	if untouched := f.one(`SELECT count(*) FROM session_chunks WHERE uid='neighbour' AND state='failed'`); untouched != 1 {
		t.Fatalf("neighbour = %v", untouched)
	}
}

// Calls that race, a webhook and the review say, release and charge the audio once.
func TestConcurrentCoveredReleasesChargeOnce(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{900, 1000, 2000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expire("owner")
	f.bucket.changed[clipKey(900)] = 0
	var wait sync.WaitGroup
	results := make([]PaidRelease, 6)
	for i := range results {
		wait.Go(func() {
			key := []string{"payment", "payment", "review"}[i%3]
			var err error
			if results[i], err = f.ReleasePaid(context.WithoutCancel(t.Context()), "owner", key, &session.AllowanceClaim{Seconds: 500, Period: "2026-12"}, false); err != nil {
				t.Errorf("release: %v", err)
			}
		})
	}
	wait.Wait()
	var chunks int64
	for _, r := range results {
		chunks += r.Chunks
	}
	if reserved := f.one(monthlyReserved); chunks != 2 || reserved != 80 {
		t.Fatalf("released %d chunks and reserved %v seconds", chunks, reserved)
	}
	if n := f.transcribe(4); n != 2 {
		t.Fatalf("transcribed %d", n)
	}
	if speech, reserved := f.one(ownerSpeechTotal), f.one(monthlyReserved); speech != 8 || reserved != 8 {
		t.Fatalf("charged %v, still reserved %v", speech, reserved)
	}
}

func TestFiniteCoverReleasesOldestFirstWithinTheLimit(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{3000, 1000, 2000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expire("owner")
	left := session.AllowanceClaim{Seconds: 90}
	if got := f.release("one", left, false); got != (PaidRelease{State: "processing", Chunks: 2, Seconds: 80, Reopened: 1, OverLimit: 1}) {
		t.Fatalf("first = %+v", got)
	}
	if newest := f.one(`SELECT capture_start_s FROM session_chunks WHERE uid='owner' AND allowance_deadline IS NOT NULL`); newest != 3000 {
		t.Fatalf("still held = %v", newest)
	}
	// The edge's number does not include what Go reserved, so the same remainder comes back.
	if got := f.release("two", left, false); got != (PaidRelease{State: "capped", OverLimit: 1}) {
		t.Fatalf("second = %+v", got)
	}
	// A refused key records nothing, so a top-up under the same key is judged afresh.
	if got := f.release("two", session.AllowanceClaim{Seconds: 120}, false); got.Chunks != 1 || got.Seconds != 40 {
		t.Fatalf("after a top-up = %+v", got)
	}
	if got := f.release("spent", session.AllowanceClaim{}, false); got != (PaidRelease{State: "none"}) {
		t.Fatalf("nothing left = %+v", got)
	}
}

// An expired chunk whose named copy is gone stays failed and costs nothing. The rest is released.
func TestExpiredAudioWithoutItsCopyStaysClosed(t *testing.T) {
	for name, current := range map[string]int64{"deleted": 0, "replaced by another copy": 2} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			for _, start := range []float64{1000, 2000, 3000, 4000} {
				admitRecording(t, f.Store, "owner", start, 40)
			}
			f.expireThrough("owner", 2000)
			f.bucket.changed[clipKey(1000)] = current
			f.bucket.changed[clipKey(3000)] = current // held audio is not looked up
			left := session.AllowanceClaim{Seconds: 80}
			want := PaidRelease{State: "processing", Chunks: 2, Seconds: 80, Reopened: 1, OverLimit: 1, Gone: 1}
			if got := f.release("payment", left, true); got != want || f.one(monthlyReserved) != 0 {
				t.Fatalf("dry run = %+v", got)
			}
			if got := f.release("payment", left, false); got != want || f.bucket.lookups != 4 {
				t.Fatalf("release = %+v after %d lookups", got, f.bucket.lookups)
			}
			const closed = `SELECT count(*) FROM session_chunks WHERE capture_start_s=1000 AND state='failed' AND allowance_deadline IS NOT NULL
 AND NOT COALESCE(metadata ? 'free_reserved',false)`
			if reserved := f.one(monthlyReserved); f.one(closed) != 1 || reserved != 80 {
				t.Fatalf("the missing copy was reopened or charged: %v reserved", reserved)
			}
			if n := f.transcribe(4); n != 2 {
				t.Fatalf("transcribed %d", n)
			}
			if got := f.release("again", left, false); got.Chunks != 1 || got.Gone != 1 {
				t.Fatalf("next call = %+v", got)
			}
			if got := f.release("last", left, false); got != (PaidRelease{State: "none", Gone: 1}) {
				t.Fatalf("only the missing copy left = %+v", got)
			}
		})
	}
}

// A storage failure is no answer about the copy: nothing is committed, and the same request succeeds later.
func TestStorageFailureLeavesTheReleaseToRetry(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expire("owner")
	f.bucket.fail = errors.New("storage unavailable")
	claim := session.AllowanceClaim{Seconds: 500, Period: "2026-12"}
	for _, dryRun := range []bool{true, false} {
		if got, err := f.ReleasePaid(t.Context(), "owner", "payment", &claim, dryRun); !errors.Is(err, f.bucket.fail) {
			t.Fatalf("release = %+v %v", got, err)
		}
	}
	if touched := f.one(`SELECT (SELECT count(*) FROM session_audio_reservations)+(SELECT count(*) FROM session_chunks WHERE allowance_deadline IS NULL)`); touched != 0 {
		t.Fatalf("a failed release wrote %v rows", touched)
	}
	f.bucket.fail = nil
	if got := f.release("payment", claim, false); got != (PaidRelease{State: "processing", Chunks: 2, Seconds: 80, Reopened: 1}) {
		t.Fatalf("retry = %+v", got)
	}
}

// The look-up holds no lock, so the row is read again under it before the chunk is reopened.
func TestExpiredAudioIsCheckedAgainUnderTheLock(t *testing.T) {
	for name, c := range map[string]struct {
		change string
		want   PaidRelease
	}{
		"another copy":         {`UPDATE session_chunks SET object_generation=2`, PaidRelease{State: "capped", OverLimit: 1}},
		"conversation deleted": {`UPDATE sessions SET deleted_at=clock_timestamp()`, PaidRelease{State: "none"}},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			f.bucket.during = func() {
				f.exec(`SELECT FROM queue_tenants,session_chunks FOR UPDATE NOWAIT`)
				f.exec(c.change)
			}
			if got := f.release("payment", fullCover, false); got != c.want {
				t.Fatalf("release = %+v", got)
			}
			if closed := f.one(`SELECT count(*) FROM session_chunks WHERE state='failed'`); closed != 1 {
				t.Fatal("reopened from an outdated look-up")
			}
		})
	}
}

func TestExpiredCopyLookupsAreBoundedPerCall(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 1)
	f.exec(`INSERT INTO session_chunks SELECT (jsonb_populate_record(c,jsonb_build_object('chunk_key',lpad(n::text,64,'0'),
 'capture_start_s',1000+n,'capture_end_s',1001+n))).* FROM session_chunks c,generate_series(1,$1::int) n`, 2*copyChecks)
	f.expireThrough("owner", 1e6)
	first := f.release("one", fullCover, false)
	if first.Reopened != copyChecks || first.OverLimit != copyChecks+1 || f.bucket.lookups != copyChecks {
		t.Fatalf("first = %+v after %d lookups", first, f.bucket.lookups)
	}
	// A whole batch of missing copies does not hide the stored one behind it.
	rows, err := f.pool.Query(t.Context(), `SELECT chunk_key FROM session_chunks WHERE state='failed' ORDER BY capture_start_s LIMIT $1`, copyChecks)
	if err != nil {
		t.Fatal(err)
	}
	missing, err := pgx.CollectRows(rows, pgx.RowTo[session.IdempotencyKey])
	if err != nil {
		t.Fatal(err)
	}
	for _, key := range missing {
		f.bucket.changed[key] = 0
	}
	if rest := f.release("two", fullCover, false); rest != (PaidRelease{State: "processing", Chunks: 1, Seconds: 1, Reopened: 1, Gone: copyChecks}) {
		t.Fatalf("rest = %+v", rest)
	}
}

func TestCoveredReleaseIsBoundedPerCall(t *testing.T) {
	f := newCoverFixture(t)
	for i := range 6 {
		admitRecording(t, f.Store, "owner", float64(10000*(i+1)), 7000)
	}
	first := f.release("one", fullCover, false)
	if first.Chunks != 4 || first.OverLimit != 2 || first.Seconds > CoverReleaseSeconds {
		t.Fatalf("first = %+v", first)
	}
	if rest := f.release("two", fullCover, false); rest.Chunks != 2 || rest.OverLimit != 0 {
		t.Fatalf("rest = %+v", rest)
	}
}

const sealed = `INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',1);`

// goReceipt is an upload that Go took from the owner in epoch.
func goReceipt(epoch int, committed bool) string {
	return fmt.Sprintf(`INSERT INTO session_external_receipts(uid,content_id,epoch,handle,committed,keys)
		VALUES ('owner',repeat('a',64),%d,'handle',%t,ARRAY['key'])`, epoch, committed)
}

// The owner left epoch 1 for Go's own epochs while audio was still held, so Python never had it.
func TestAudioOfAnEpochGoContinuedComesBackOnce(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.exec(`INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',2);` + goReceipt(2, true) + ";" + goReceipt(3, true))
	f.exec(`INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at,capture_start_s,capture_end_s)
		VALUES ('owner','elsewhere',now(),now(),5000,5040)`)
	if owners := f.due(); !slices.Equal(owners, []string{"owner"}) {
		t.Fatalf("due = %v", owners)
	}
	first := f.release("one", fullCover, false)
	if first.Reopened == 0 || first.Reopened != first.Chunks {
		t.Fatalf("first = %+v", first)
	}
	if again := f.release("two", fullCover, false); again != (PaidRelease{State: "none"}) {
		t.Fatalf("again = %+v", again)
	}
}

func TestOldExpiredAudioComesBackOnlyUnderAHold(t *testing.T) {
	for name, age := range map[string]string{
		"by its admission": `UPDATE session_chunks SET object_generation=1,received_at=clock_timestamp()-interval '13 days 21 hours'`,
		"by its copy":      `UPDATE session_chunks SET object_generation=(extract(epoch FROM clock_timestamp()-interval '40 days')*1000000)::bigint`,
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			f.exec(age)
			if owners := f.due(); len(owners) != 0 {
				t.Fatalf("due = %v", owners)
			}
			if got := f.release("plain", fullCover, false); got.Chunks != 0 || got.Gone == 0 || got.State != "none" {
				t.Fatalf("without a hold = %+v", got)
			}
			f.bucket.held = true
			f.exec(`UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"untrusted_capture":true}'`)
			if got := f.release("guessed", fullCover, false); got.Chunks != 0 || got.Gone == 0 {
				t.Fatalf("with a guessed time = %+v", got)
			}
			f.exec(`UPDATE session_chunks SET metadata=metadata-'untrusted_capture'`)
			if got := f.release("held", fullCover, false); got.Reopened == 0 || got.Gone != 0 {
				t.Fatalf("under a hold = %+v", got)
			}
		})
	}
}

// A phone that was refused can cut the same audio differently and send it again.
func TestExpiredAudioSentAgainStaysClosed(t *testing.T) {
	for name, c := range map[string]struct {
		start, sound  float64
		state, source string
		open          bool
	}{
		"transcribed since":    {1000, 40, "complete", "omi", false},
		"silent since":         {1000, 40, "silent", "omi", false},
		"waiting its turn":     {1000, 40, "pending", "omi", false},
		"partly transcribed":   {990, 16, "complete", "omi", false},
		"only neighbours":      {1039, 40, "complete", "omi", true},
		"the new copy expired": {1000, 40, "failed", "omi", true},
		"the phone's own":      {1000, 40, "complete", "phone", true},
	} {
		t.Run(name, func(t *testing.T) {
			f := newCoverFixture(t)
			admitRecording(t, f.Store, "owner", 1000, 40)
			f.expire("owner")
			f.exec(`UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"source":"omi"}'`)
			f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,kind,state,capture_start_s,capture_end_s,metadata)
				SELECT uid,'other',CASE WHEN $1::text<>'silent' THEN session_id END,'external_upload',$1,$2,$3,jsonb_build_object('source',$4::text)
				FROM sessions WHERE uid='owner' LIMIT 1`, c.state, c.start, c.start+c.sound, c.source)
			got := f.release("one", fullCover, false)
			if open := got.Reopened > 0; open != c.open || open == (got.SentAgain > 0) {
				t.Fatalf("release = %+v", got)
			}
		})
	}
}

// Two cuts of the same audio expired: one comes back.
func TestOneOfTwoExpiredCutsComesBack(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	admitRecording(t, f.Store, "owner", 1003, 38)
	f.expireThrough("owner", 2000)
	got := f.release("one", fullCover, false)
	if got.Reopened == 0 || got.SentAgain == 0 || got.Seconds > 45 {
		t.Fatalf("release = %+v", got)
	}
	if again := f.release("two", fullCover, false); again.Chunks != 0 || again.SentAgain != got.SentAgain {
		t.Fatalf("again = %+v", again)
	}
}

func TestSpanCovered(t *testing.T) {
	done := []span{{0, 10}, {20, 30}, {50, 60}}
	for _, c := range []struct {
		c            span
		picked, want float64
	}{
		{span{10, 20}, 0, 0},
		{span{5, 25}, 0, 10},
		{span{0, 60}, 0, 30},
		{span{12, 40}, 22, 18},
		{span{12, 18}, 100, 6},
		{span{40, 45}, 30, 0},
	} {
		if got := c.c.covered(done, c.picked); got != c.want {
			t.Errorf("%v after %v covered = %v, want %v", c.c, c.picked, got, c.want)
		}
	}
}

func TestAudioStaysClosedBehindEveryFence(t *testing.T) {
	for name, c := range map[string]struct {
		fence string
		held  bool // the fence also keeps audio that is still held
	}{
		"audio deleted":         {fence: `UPDATE session_chunks SET object_uri=NULL,object_generation=NULL`},
		"audio cleanup due":     {fence: `UPDATE session_chunks SET staging_purge_at=clock_timestamp()`},
		"conversation deleted":  {fence: `UPDATE sessions SET deleted_at=clock_timestamp()`, held: true},
		"deletion queued":       {fence: `INSERT INTO session_privacy_purges(uid,conversation_id) SELECT uid,session_id FROM sessions`, held: true},
		"account being deleted": {fence: `INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','')`, held: true},
		"owner refused":         {fence: `INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),0,'',true,false)`, held: true},
		"privacy purge since":   {fence: `INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('owner',now(),1,'',false,false)`},
		"retention hold":        {fence: `INSERT INTO session_record_retention(uid,conversation_id,blocked) SELECT uid,session_id,true FROM sessions`, held: true},
		"handback may be done":  {fence: `INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',9)`},
		"Go came back later":    {fence: sealed + goReceipt(3, true)},
		"a later handback":      {fence: goReceipt(2, true) + `; INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',2)`},
		"another cut deleted":   {fence: `INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at,capture_start_s,capture_end_s) VALUES ('owner','gone',now(),now(),1003,1030)`},
		"deletion not measured": {fence: `INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','gone')`},
		"upload not admitted":   {fence: sealed + goReceipt(2, false)},
		"time was a guess":      {fence: sealed + goReceipt(2, true) + `; UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"untrusted_capture":true}'`},
		"failed early":          {fence: `UPDATE session_chunks SET settled_at=allowance_deadline-interval '1 second'`},
		"failed without a hold": {fence: `UPDATE session_chunks SET allowance_deadline=NULL`},
		"was sent":              {fence: `UPDATE session_chunks SET reserved_at=now(),reservation='1',authorized_at=now()`},
		"journal audio":         {fence: `UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"journal_content":"x"}'`},
		"own key":               {fence: `UPDATE session_chunks SET metadata=COALESCE(metadata,'{}')||'{"funding":"byok"}'`, held: true},
	} {
		t.Run(name, func(t *testing.T) {
			for _, expired := range []bool{true, false} {
				if !expired && !c.held {
					continue
				}
				f := newCoverFixture(t)
				admitRecording(t, f.Store, "owner", 1000, 40)
				if expired {
					f.expire("owner")
				} else {
					f.exec(`UPDATE session_chunks SET allowance_deadline=statement_timestamp()+interval '1 hour'`)
				}
				if owners := f.due(); !slices.Equal(owners, []string{"owner"}) {
					t.Fatalf("expired %t: listed before the fence = %v", expired, owners)
				}
				f.exec(c.fence)
				if owners := f.due(); len(owners) != 0 {
					t.Fatalf("expired %t: listed = %v", expired, owners)
				}
				got, err := f.ReleasePaid(t.Context(), "owner", "review", &session.AllowanceClaim{Funded: true}, false)
				if name == "owner refused" {
					if !errors.Is(err, queue.ErrErased) { // the whole owner is refused before any audio is read
						t.Fatalf("expired %t: refused owner = %+v %v", expired, got, err)
					}
				} else if err != nil || got != (PaidRelease{State: "none"}) {
					t.Fatalf("expired %t: release = %+v %v", expired, got, err)
				}
				if moved := f.one(`SELECT count(*) FROM session_chunks WHERE state='pending' AND ready_at<'infinity'`); moved != 0 {
					t.Fatalf("expired %t: released %v", expired, moved)
				}
			}
		})
	}
}

// The release commits between the resend's check and its write to the bucket.
func TestAReleaseDuringAResendReadsTheNewCopy(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	var key session.IdempotencyKey
	var old session.ObjectRef
	if err := f.pool.QueryRow(t.Context(), `SELECT chunk_key,object_uri,object_generation FROM session_chunks LIMIT 1`).Scan(&key, &old.URI, &old.Generation); err != nil {
		t.Fatal(err)
	}
	if got := f.release("cover", fullCover, false); got.Reopened == 0 {
		t.Fatalf("release = %+v", got)
	}
	fresh := session.ObjectRef{URI: old.URI, Generation: old.Generation + 1}
	if err := f.queue.Tenant(t.Context(), "owner", func(sc *queue.Scope) error {
		return f.Replaced(t.Context(), sc.Admitting(), key, old, fresh)
	}); err != nil {
		t.Fatal(err)
	}
	var state string
	var generation int64
	if err := f.pool.QueryRow(t.Context(), `SELECT state,object_generation FROM session_chunks WHERE chunk_key=$1`, key).Scan(&state, &generation); err != nil || state != "pending" || generation != fresh.Generation {
		t.Fatalf("row = %s %d %v", state, generation, err)
	}
}

// A phone's second upload replaces the copy of an expired chunk and keeps when its audio first arrived.
func TestAReplacedCopyIsJudgedByItsOwnAge(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.exec(`UPDATE session_chunks SET received_at=clock_timestamp()-interval '15 days',
		object_generation=(extract(epoch FROM clock_timestamp()-interval '5 days')*1000000)::bigint`)
	if owners := f.due(); !slices.Equal(owners, []string{"owner"}) {
		t.Fatalf("due = %v", owners)
	}
	if got := f.release("cover", fullCover, false); got.Reopened == 0 {
		t.Fatalf("release = %+v", got)
	}
}
