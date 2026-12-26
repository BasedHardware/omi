package sessionstore

import (
	"fmt"
	"slices"
	"testing"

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

// A tenth of a long chunk would be most of a minute transcribed and charged twice.
func TestALongRecordingSentAgainInPartStaysClosed(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	f.exec(`UPDATE session_chunks SET capture_end_s=1110`)
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,kind,state,capture_start_s,capture_end_s,metadata)
		SELECT uid,'again',session_id,'external_upload','complete',1000,1009,metadata FROM session_chunks`)
	if got := f.release("one", fullCover, false); got != (PaidRelease{State: "none", SentAgain: 1}) || f.bucket.lookups != 0 {
		t.Fatalf("release = %+v after %d lookups", got, f.bucket.lookups)
	}
	f.exec(`UPDATE session_chunks SET capture_end_s=1001 WHERE chunk_key='again'`)
	if got := f.release("two", fullCover, false); got.Reopened != 1 || got.SentAgain != 0 {
		t.Fatalf("a neighbour that overlaps by a second = %+v", got)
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
	f.automatic = true // a schedule neither looks at them nor counts them
	if got := f.release("review", fullCover, true); got != (PaidRelease{State: "processing", Chunks: 1, Seconds: 1, Reopened: 1}) || f.bucket.lookups != 1 {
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
