package sessionstore

import (
	"fmt"
	"slices"
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// The owner left epoch 1 for Go's own epochs while audio was still held, so Python never had it.
func TestAudioOfAnEpochGoContinuedComesBackOnce(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.exec(`INSERT INTO session_engine_seals(uid,sealed_through) VALUES ('owner',2);` + goReceipt(2, true) + ";" + goReceipt(3, true))
	f.exec(`INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at,capture_start_s,capture_end_s)
		VALUES ('owner','bss_elsewhere',now(),now(),5000,5040)`)
	if owners := f.due(); len(owners) != 0 {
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
			if got := f.release("guessed", fullCover, true); got != (PaidRelease{State: "none", Unproven: 1}) {
				t.Fatalf("with a guessed time = %+v", got)
			}
			f.exec(`UPDATE session_chunks SET metadata=metadata-'untrusted_capture'`)
			if got := f.release("held", fullCover, false); got.Reopened == 0 || got.Gone != 0 {
				t.Fatalf("under a hold = %+v", got)
			}
		})
	}
}

// Years of rows whose copies are gone cost a release a bounded look-up and hide neither
// recent audio nor the copies a hold kept.
func TestOldRowsDoNotHoldUpARelease(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1e6, 1)
	f.exec(`INSERT INTO session_chunks SELECT (jsonb_populate_record(c,jsonb_build_object('chunk_key',lpad(n::text,64,'0'),
 'capture_start_s',1000+n,'capture_end_s',1001+n,'object_generation',
 (extract(epoch FROM clock_timestamp()-interval '40 days'-n*interval '1 minute')*1000000)::bigint))).*
 FROM session_chunks c,generate_series(1,$1::int) n`, 2*oldChecks)
	f.expireThrough("owner", 2e6)
	f.bucket.held = true
	for n := 2; n <= 2*oldChecks; n++ { // all but the latest old copy
		f.bucket.changed[session.IdempotencyKey(fmt.Sprintf("%064d", n))] = 0
	}
	f.automatic = true // an ordinary payment counts closed rows without bucket reads
	if got := f.release("review", fullCover, true); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 1, Reopened: 1, Closed: 2 * oldChecks}) || f.bucket.lookups != 1 {
		t.Fatalf("review = %+v after %d lookups", got, f.bucket.lookups)
	}
	f.automatic, f.bucket.lookups = false, 0
	first := f.release("one", fullCover, false)
	if first.Reopened != 2 || first.OverLimit == 0 || f.bucket.lookups != copyChecks {
		t.Fatalf("first = %+v after %d lookups", first, f.bucket.lookups)
	}
	f.bucket.lookups = 0
	if rest := f.release("two", fullCover, false); rest != (PaidRelease{State: "none", Gone: oldChecks, NotConsidered: 513}) || f.bucket.lookups != oldChecks {
		t.Fatalf("rest = %+v after %d lookups", rest, f.bucket.lookups)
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

// A release cannot split a file at the end of the previous upload. Three seconds
// of overlap must not strand the next 37 seconds, even on a later payment.
func TestPaymentKeepsNewSpeechAcrossOverlappingUploads(t *testing.T) {
	for _, split := range []bool{false, true} {
		t.Run(fmt.Sprintf("separate_payments_%t", split), func(t *testing.T) {
			f := newCoverFixture(t)
			f.automatic = true
			f.DisableRepeatCheck = false
			admitRecording(t, f.Store, "owner", 1000, 40)
			admitRecording(t, f.Store, "owner", 1037, 40)
			f.expireThrough("owner", 1100)
			claim, want := fullCover, int64(2)
			if split {
				claim, want = session.AllowanceClaim{Seconds: 40}, 1
			}
			got := f.release("first", claim, false)
			if got.Reopened != want || got.Seconds != 40*float64(want) || got.OverLimit != 2-want || f.transcribe(7) != int(want) {
				t.Fatalf("first = %+v", got)
			}
			if split && len(f.due()) != 1 {
				t.Fatal("remaining upload lost its scheduled review")
			}
			f.exec("UPDATE session_chunks SET received_at=now()-CASE WHEN now()<'2027-01-11 14:00:00+00' THEN interval '13 days 19 hours' ELSE interval '6 days 19 hours' END")
			if next := f.release("second", fullCover, false); next.Reopened != 2-want || f.transcribe(7) != int(2-want) {
				t.Fatalf("next = %+v", next)
			}
			f.exec("UPDATE session_chunks SET received_at=now()-interval '15 days'")
			if last := f.release("last", fullCover, false); last.Chunks != 0 || f.one("SELECT count(*) FROM session_chunks WHERE state='complete'") != 2 {
				t.Fatalf("after cutoff = %+v", last)
			}
		})
	}
}

func TestMissingCopyMarkRequiresTheSameExpiredGeneration(t *testing.T) {
	f := newCoverFixture(t)
	for _, start := range []float64{1000, 2000, 3000} {
		admitRecording(t, f.Store, "owner", start, 40)
	}
	f.expireThrough("owner", 3000)
	f.exec("UPDATE session_chunks SET object_generation=10")
	f.bucket.changed[clipKey(1000)] = 0
	f.bucket.changed[clipKey(2000)] = 0
	f.bucket.changed[clipKey(3000)] = 0
	ctx := t.Context()
	err := f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		copies, err := f.expiredCopies(ctx, sc.Admitting(), false)
		if err != nil {
			return err
		}
		copies.waiting = 1
		f.exec("UPDATE session_chunks SET object_generation=11 WHERE capture_start_s=2000")
		f.exec("UPDATE session_chunks SET state='pending',settled_at=NULL WHERE capture_start_s=3000")
		return pg.InTx(ctx, f.pool, func(tx pgx.Tx) error {
			return copies.markGone(ctx, tx, "owner")
		})
	})
	if err != nil || f.one("SELECT count(*) FROM session_chunks WHERE metadata ? 'copy_gone'") != 1 ||
		f.one("SELECT (metadata->>'copy_gone')::int FROM session_chunks WHERE capture_start_s=1000") != 10 {
		t.Fatalf("only the unchanged expired copy should be marked gone: %v", err)
	}
}

func TestBarredCopyIsNotMissing(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.bucket.barred = true
	ctx := t.Context()
	if err := f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		copies, err := f.expiredCopies(ctx, sc.Admitting(), false)
		if len(copies.barred) != 1 || len(copies.gone) != 0 || len(copies.missing) != 0 || len(copies.keys) != 0 {
			t.Errorf("barred copy counted as missing or readable")
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
}

func TestGuessedTimeDoesNotSpendTheOldCopyBudget(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.exec(`UPDATE session_chunks SET received_at=now()-interval '20 days', object_generation=1,
		metadata=metadata||'{"untrusted_capture":true}'`)
	var behind int
	if err := f.pool.QueryRow(t.Context(), oldBehindSQL, "owner", 0, true).Scan(&behind); err != nil || behind != 0 {
		t.Fatalf("guessed time used the old copy budget: %d %v", behind, err)
	}
}

func TestDueChargeWaitsForACompleteFirstComparison(t *testing.T) {
	f := newCoverFixture(t)
	f.crowd(101000, recordedReads+1)
	ctx := t.Context()
	if err := f.queue.Tenant(ctx, "owner", func(sc *queue.Scope) error {
		c := coveredChunk{key: clipKey(102000), at: span{102000, 102040}, dated: true, due: true}
		read, err := f.compareRecordings(ctx, sc.Admitting(), []coveredChunk{c}, false)
		if _, ok := read[c.key]; ok {
			t.Error("a partial comparison settled the first due charge")
		}
		return err
	}); err != nil {
		t.Fatal(err)
	}
}
