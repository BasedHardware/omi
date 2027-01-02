package sessionstore

import (
	"crypto/sha256"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

var claimNow = time.Date(2026, 12, 15, 12, 0, 0, 0, time.UTC)

const claimMonth = "2026-12"

func metered(seconds int64) *session.AllowanceClaim {
	return &session.AllowanceClaim{Seconds: seconds, Period: claimMonth}
}

var funded = &session.AllowanceClaim{Funded: true, Period: claimMonth}

// claimStore holds owners as Go reads them: a promo or credit owner is plain Basic here.
func claimStore(t *testing.T, owners map[string]map[string]any) *Store {
	t.Helper()
	s, _ := testStore(t)
	b := docstoretest.Open(t)
	for uid, fields := range owners {
		if _, err := b.Raw.Doc("users/"+uid).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	s.Plans = &PlanReader{Docs: b.Store, Clock: clock.Fixed{T: claimNow}}
	return s
}

var plusPlan = map[string]any{"subscription": map[string]any{
	"plan": "plus", "status": "active", "current_period_end": claimNow.Add(90 * 24 * time.Hour).Unix()}}

// admitClaimed admits one pending chunk under the edge's decision.
func admitClaimed(t *testing.T, s *Store, uid string, start, duration float64, claim *session.AllowanceClaim) {
	t.Helper()
	if err := tryAdmitClaimed(t, s, uid, start, duration, claim); err != nil {
		t.Fatal(err)
	}
}

func tryAdmitClaimed(t *testing.T, s *Store, uid string, start, duration float64, claim *session.AllowanceClaim) error {
	t.Helper()
	return s.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		key := session.Key(uid, start, sha256.Sum256([]byte("clip")))
		_, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), key.UploadID(), []session.Chunk{{
			UID: uid, Key: key, CaptureStart: start, CaptureEnd: start + duration,
			State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/clip", Generation: 1},
		}}, session.UploadDetails{Files: 1, Lane: "fresh", Allowance: claim})
		return err
	})
}

// chunkSeconds sums chunk seconds of one owner that are held (parked) or claimable.
func chunkSeconds(t *testing.T, s *Store, uid string, held bool) float64 {
	t.Helper()
	var total float64
	err := s.pool.QueryRow(t.Context(), `SELECT COALESCE(sum(capture_end_s-capture_start_s),0) FROM session_chunks
 WHERE uid=$1 AND (ready_at='infinity')=$2`, uid, held).Scan(&total)
	if err != nil {
		t.Fatal(err)
	}
	return total
}

func reservedSeconds(t *testing.T, s *Store, uid, key string) float64 {
	t.Helper()
	var total float64
	err := s.pool.QueryRow(t.Context(), `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations
 WHERE uid=$1 AND request_key=$2`, uid, key).Scan(&total)
	if err != nil {
		t.Fatal(err)
	}
	return total
}

// Go admits exactly what the edge decided, whatever plan it reads for the owner.
func TestGoAdmitsWhatTheEdgeAllowedForEveryOwnerState(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{
		"promo-only": {}, "support-credit": {}, "reviewer": {}, "grace": {}, "free-left": {}, "free-used": {},
		"free-old-edge": {}, "plus-under": plusPlan, "plus-over": plusPlan, "paid-old-edge": plusPlan,
		"plus-funded": plusPlan, "plus-zero": plusPlan, "free-zero": {}, "funded-any-month": {},
		"last-month-seconds": {}, "old-month-seconds": {},
	})
	for _, tc := range []struct {
		uid   string
		claim *session.AllowanceClaim
		want  float64 // of 100 seconds offered
	}{
		{"promo-only", funded, 100},
		{"reviewer", funded, 100},
		{"grace", funded, 100},
		{"plus-funded", funded, 100},
		{"support-credit", metered(100), 100},
		{"free-left", metered(100), 100},
		{"free-used", nil, 0},
		{"free-old-edge", nil, 0},
		{"paid-old-edge", nil, 100},
		{"plus-under", metered(100), 100},
		// Python admits the whole upload while anything is left and charges what it transcribes.
		{"plus-over", metered(40), 100},
		// A signed zero is a refusal Go holds on, for a paid-looking owner too.
		{"plus-zero", metered(0), 0},
		{"free-zero", metered(0), 0},
		{"funded-any-month", &session.AllowanceClaim{Funded: true, Period: "2026-10"}, 100},
		{"last-month-seconds", &session.AllowanceClaim{Seconds: 100, Period: "2026-11"}, 100},
		{"old-month-seconds", &session.AllowanceClaim{Seconds: 100, Period: "2026-10"}, 0},
	} {
		admitClaimed(t, s, tc.uid, 1000, 100, tc.claim)
		if got := chunkSeconds(t, s, tc.uid, false); got != tc.want {
			t.Errorf("%s: claimable %v, want %v", tc.uid, got, tc.want)
		}
		if got := chunkSeconds(t, s, tc.uid, true); got != 100-tc.want {
			t.Errorf("%s: held %v, want %v", tc.uid, got, 100-tc.want)
		}
	}
	// A funded decision charges nothing; a metered one charges what it admitted, paid or not.
	if got := reservedSeconds(t, s, "promo-only", "monthly:"+claimMonth); got != 0 {
		t.Errorf("funded owner charged %v", got)
	}
	for uid, want := range map[string]float64{"support-credit": 100, "plus-under": 100, "free-left": 100, "plus-over": 100, "plus-zero": 0} {
		if got := reservedSeconds(t, s, uid, "monthly:"+claimMonth); got != want {
			t.Errorf("%s reserved %v, want %v", uid, got, want)
		}
	}
}

// Held audio carries no reservation and admitted audio carries exactly its own,
// so retiring or settling a held row can never credit seconds that were not charged.
func TestHeldAudioNeverCarriesAReservation(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"free": {}})
	for i := range 4 {
		admitClaimed(t, s, "free", float64(1000*(i+1)), 300, metered(600))
	}
	var held, both, admitted, reserved int
	if err := s.pool.QueryRow(t.Context(), `SELECT
 count(*) FILTER (WHERE ready_at='infinity'),
 count(*) FILTER (WHERE ready_at='infinity' AND COALESCE(metadata ? 'free_reserved',false)),
 count(*) FILTER (WHERE ready_at<>'infinity'),
 count(*) FILTER (WHERE ready_at<>'infinity' AND (metadata->>'free_reserved')::float8=300)
 FROM session_chunks WHERE uid='free'`).Scan(&held, &both, &admitted, &reserved); err != nil {
		t.Fatal(err)
	}
	if held != 2 || both != 0 || admitted != 2 || reserved != 2 {
		t.Fatalf("held %d (%d reserved), admitted %d (%d reserved); want 2 (0), 2 (2)", held, both, admitted, reserved)
	}
}

func TestMeteredClaimAdmitsOnlyWithinTheEdgeRemainderAcrossUploads(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"free": {}})
	admitClaimed(t, s, "free", 1000, 300, metered(600))
	admitClaimed(t, s, "free", 2000, 300, metered(600))
	admitClaimed(t, s, "free", 3000, 300, metered(600))
	if got := chunkSeconds(t, s, "free", false); got != 600 {
		t.Fatalf("claimable = %v, want 600", got)
	}
	// A stale remainder cannot spend it again; replays charge nothing.
	admitClaimed(t, s, "free", 4000, 300, metered(600))
	for range 3 {
		admitClaimed(t, s, "free", 1000, 300, metered(600))
	}
	if got := chunkSeconds(t, s, "free", false); got != 600 {
		t.Fatalf("claimable = %v, want 600", got)
	}
	if got := reservedSeconds(t, s, "free", "monthly:"+claimMonth); got != 600 {
		t.Fatalf("reserved = %v, want 600", got)
	}
	// A remainder that is larger later in the month (an upload read after more was credited) is the new bound.
	admitClaimed(t, s, "free", 5000, 100, metered(700))
	admitClaimed(t, s, "free", 6000, 100, metered(700))
	if got := chunkSeconds(t, s, "free", false); got != 700 {
		t.Fatalf("claimable = %v, want 700", got)
	}
}

// Python used 200 of 300 free minutes: the edge says 100 minutes remain. Go's own 100
// minutes never reach that number, so the next upload gets nothing.
func TestMeteredClaimCountsEverythingGoAdmittedAgainstTheEdgeRemainder(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"free": {}})
	admitClaimed(t, s, "free", 1000, 6000, metered(6000))
	admitClaimed(t, s, "free", 20000, 60, metered(6000))
	if got := chunkSeconds(t, s, "free", false); got != 6000 {
		t.Fatalf("claimable = %v, want 6000", got)
	}
	if got := chunkSeconds(t, s, "free", true); got != 60 {
		t.Fatalf("held = %v, want 60", got)
	}
}

func TestMeteredClaimHoldsUnderConcurrentUploads(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"free": {}})
	var g sync.WaitGroup
	for i := range 12 {
		g.Go(func() {
			if err := tryAdmitClaimed(t, s, "free", float64(1000*(i+1)), 200, metered(600)); err != nil {
				t.Error(err)
			}
		})
	}
	g.Wait()
	if got := chunkSeconds(t, s, "free", false); got != 600 {
		t.Fatalf("concurrent uploads admitted %v seconds against a 600 second remainder", got)
	}
}

func TestMeteredClaimRenewsWithTheMonth(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"free": {}})
	admitClaimed(t, s, "free", 1000, 500, metered(600))
	s.Plans.Clock = clock.Fixed{T: claimNow.AddDate(0, 1, 0)}
	admitClaimed(t, s, "free", 40000, 500, &session.AllowanceClaim{Seconds: 600, Period: "2027-01"})
	if got := reservedSeconds(t, s, "free", "monthly:2027-01"); got != 500 {
		t.Fatalf("new month reserved %v, want 500", got)
	}
}

// Python admits an upload while anything is left, so a clip that crosses the
// limit is admitted with every shorter clip of its upload, and the next upload
// finds nothing left.
func TestAClipThatCrossesTheRemainderDoesNotBlockTheShorterOnesBesideIt(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"free": {}})
	err := s.queue.Tenant(t.Context(), "free", func(sc *queue.Scope) error {
		chunks := make([]session.Chunk, 0, 3)
		for i, d := range []float64{3600, 30, 20} {
			key := session.Key("free", float64(1000*(i+1)), sha256.Sum256([]byte("clip")))
			chunks = append(chunks, session.Chunk{UID: "free", Key: key, CaptureStart: float64(1000 * (i + 1)),
				CaptureEnd: float64(1000*(i+1)) + d, State: session.Pending, Route: session.GPU,
				Object: session.ObjectRef{URI: "gs://test/clip", Generation: 1}})
		}
		_, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), chunks[0].Key.UploadID(), chunks,
			session.UploadDetails{Files: 3, Lane: "fresh", Allowance: metered(600)})
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	if got := chunkSeconds(t, s, "free", true); got != 0 {
		t.Fatalf("held %v of one upload that began with time left", got)
	}
	admitClaimed(t, s, "free", 9000, 10, metered(600))
	if got := chunkSeconds(t, s, "free", true); got != 10 {
		t.Fatalf("the next upload held %v, want 10: nothing is left", got)
	}
}

// Seconds the Process choice released are taken off the signed remainder.
func TestSecondsReleasedByTheProcessChoiceCountAgainstTheClaim(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"free": {}})
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO queue_tenants(uid) VALUES ('free') ON CONFLICT DO NOTHING`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO owner_usage(uid) VALUES ('free') ON CONFLICT DO NOTHING`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds) VALUES ('free','process-choice-digest',$1,'processing',600)`, claimMonth); err != nil {
		t.Fatal(err)
	}
	admitClaimed(t, s, "free", 1000, 100, metered(600))
	if got := chunkSeconds(t, s, "free", true); got != 100 {
		t.Fatalf("held %v, want 100: Process already used the 600 seconds", got)
	}
}

// Support credit is granted while audio waits in Go, then spent across both engines:
// the edge signs credit plus plan, Go charges what it admits, and the sum cannot pass it.
func TestSupportCreditSpentAcrossBothEnginesNeverPassesTheGrant(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"credit": {}})
	admitClaimed(t, s, "credit", 1000, 100, nil) // no decision yet: held
	if got := chunkSeconds(t, s, "credit", true); got != 100 {
		t.Fatalf("held %v, want 100", got)
	}
	// Python has 300 seconds of plan and credit left and took 120 of them live; Go gets what is left.
	admitClaimed(t, s, "credit", 2000, 100, metered(180))
	admitClaimed(t, s, "credit", 3000, 100, metered(180))
	admitClaimed(t, s, "credit", 4000, 100, metered(180))
	if got := chunkSeconds(t, s, "credit", false); got != 200 {
		t.Fatalf("Go admitted %v of a 180 second remainder, want two 100 second uploads", got)
	}
}

func processFor(t *testing.T, s *Store, uid, key string, now time.Time) (string, float64) {
	t.Helper()
	var state string
	var seconds float64
	err := s.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		out, done, err := s.processHeld(t.Context(), sc.Admitting(), key, AudioPlan{Now: now}, releaseMode{})
		state, seconds = out.State, done.Seconds
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
	return state, seconds
}

func leftFor(t *testing.T, s *Store, uid string, now time.Time) (float64, bool) {
	t.Helper()
	left, known, err := ownerLeft(t.Context(), s.pool, uid, AudioPlan{Now: now}.period(), now)
	if err != nil {
		t.Fatal(err)
	}
	return left, known
}

// One function decides what is left for admission, the Process choice and the
// subscription view: the latest signed decision minus what Go reserved.
func TestProcessAndTheSubscriptionViewUseTheSignedDecision(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"heavy": {}})
	admitClaimed(t, s, "heavy", 1000, 600, nil) // held: no decision
	if state, _ := processFor(t, s, "heavy", "k0", claimNow); state != "waiting_choice" {
		t.Fatalf("with no decision Process answered %q, want waiting_choice", state)
	}
	if got := reservedSeconds(t, s, "heavy", "k0"); got != 0 {
		t.Fatalf("a refused Process wrote a receipt: %v", got)
	}
	// Python used nearly all the month: the edge allows 50 seconds. A 600 s clip stays held.
	admitClaimed(t, s, "heavy", 5000, 20, metered(50))
	if left, known := leftFor(t, s, "heavy", claimNow); !known || left != 30 {
		t.Fatalf("left = %v, %v; want 30", left, known)
	}
	if state, seconds := processFor(t, s, "heavy", "k1", claimNow); state != "capped" || seconds != 0 {
		t.Fatalf("Process released %v (%s) against 30 seconds left", seconds, state)
	}
	// A short held clip fits and what it takes comes off the same number.
	admitClaimed(t, s, "heavy", 9000, 1, nil)
	if state, seconds := processFor(t, s, "heavy", "k2", claimNow); state != "processing" || seconds != 1 {
		t.Fatalf("Process = %s %v", state, seconds)
	}
	if left, _ := leftFor(t, s, "heavy", claimNow); left != 29 {
		t.Fatalf("left after Process = %v, want 29", left)
	}
}

// Publishing on or off, the same seconds are taken off once: the signed number
// already holds what Go settled and published, and so do the reservations.
func TestWhatIsLeftIsTheSameWithPublishingOnAndOff(t *testing.T) {
	t.Parallel()
	for name, signed := range map[string]int64{"off": 100, "on": 160} { // on: 60 published seconds added back
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			s := claimStore(t, map[string]map[string]any{"o": {}})
			admitClaimed(t, s, "o", 1000, 60, metered(100))   // Go admitted 60 earlier; its settled seconds may be published since
			admitClaimed(t, s, "o", 2000, 1, metered(signed)) // the next decision: on, it adds those 60 back
			left, known := leftFor(t, s, "o", claimNow)
			want := float64(signed) - 61
			if !known || left != want {
				t.Fatalf("left = %v, %v; want %v", left, known, want)
			}
		})
	}
}

func TestADecisionDoesNotCarryIntoTheNextMonthOrOutliveItsAge(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"o": {}})
	admitClaimed(t, s, "o", 1000, 10, metered(100))
	if _, known := leftFor(t, s, "o", claimNow.Add(claimTTL+time.Minute)); known {
		t.Fatal("an old decision still stands")
	}
	if _, known := leftFor(t, s, "o", claimNow.AddDate(0, 1, 0)); known {
		t.Fatal("last month's decision stands in a new month")
	}
	if state, _ := processFor(t, s, "o", "later", claimNow.Add(time.Hour)); state != "waiting_choice" {
		t.Fatalf("state = %s", state)
	}
}

// Admission and Process under the same tenant lock never pass the signed number.
func TestConcurrentAdmissionAndProcessNeverPassTheSignedDecision(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"o": {}})
	for i := range 4 {
		admitClaimed(t, s, "o", float64(100000+1000*i), 100, nil) // held, one hundred seconds each
	}
	admitClaimed(t, s, "o", 1, 1, metered(600))
	var g sync.WaitGroup
	for i := range 8 {
		g.Go(func() {
			if err := tryAdmitClaimed(t, s, "o", float64(1000*(i+1)), 100, metered(600)); err != nil {
				t.Error(err)
			}
			processFor(t, s, "o", "p"+string(rune('a'+i)), claimNow)
		})
	}
	g.Wait()
	var used float64
	if err := s.pool.QueryRow(t.Context(), `SELECT COALESCE(sum(seconds),0) FROM session_audio_reservations
 WHERE uid='o' AND request_key !~ $1`, receiptKeys).Scan(&used); err != nil {
		t.Fatal(err)
	}
	if used > 701 { // the opening second, and an upload that began with time left may cross by its own length
		t.Fatalf("reserved %v against a signed 600", used)
	}
}

// The release when an owner becomes paid carries no decision and must work as it
// did before: every held chunk is released, never "waiting_choice".
func TestAPaidReleaseWithNoDecisionStillReleasesEverything(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{"becameplus": {}}) // free in Go's eyes while its chunk was held
	admitClaimed(t, s, "becameplus", 1000, 600, nil)                // held, and no decision was ever recorded
	var state string
	var seconds float64
	err := s.queue.Tenant(t.Context(), "becameplus", func(sc *queue.Scope) error {
		plan := AudioPlan{Plan: "plus", PaidUntil: claimNow.Add(30 * 24 * time.Hour).Unix(), Now: claimNow}
		out, done, err := s.processHeld(t.Context(), sc.Admitting(), "paid-release", plan, releaseMode{Rate: PaidReleaseRate})
		state, seconds = out.State, done.Seconds
		return err
	})
	if err != nil || state != "processing" || seconds != 600 {
		t.Fatalf("paid release = %q %v %v", state, seconds, err)
	}
}

// The edge answers for one recording of a Free owner with minutes left. What the owner's uploads may still use
// stays the number the last upload was signed with.
func TestAFundedRecordingIsNotHeldAndLeavesTheUploadDecisionAlone(t *testing.T) {
	t.Parallel()
	s := claimStore(t, map[string]map[string]any{recordOwner: {}})
	admitClaimed(t, s, recordOwner, 10, 5, metered(600))
	for start, want := range map[float64]struct {
		claim *session.AllowanceClaim
		held  float64
	}{100: {funded, 0}, 5000: {nil, 1}} {
		if _, err := admitRecord(t, s, s.queue, session.UploadDetails{Files: 1, Lane: "fresh", Kind: session.NativeRecord, Allowance: want.claim,
			RecordRanges: []session.RecordRange{{Start: start, End: start + 1, Revision: 1}}}, recordChunk(start, "clip", "recording")); err != nil {
			t.Fatal(err)
		}
		var held float64
		if err := s.pool.QueryRow(t.Context(), `SELECT count(*) FROM session_chunks WHERE capture_start_s=$1 AND ready_at='infinity'`, start).Scan(&held); err != nil || held != want.held {
			t.Fatalf("recording at %v: held %v, want %v: %v", start, held, want.held, err)
		}
	}
	if allowed, reserved := reservedSeconds(t, s, recordOwner, "claim:"+claimMonth), reservedSeconds(t, s, recordOwner, "monthly:"+claimMonth); allowed != 600 || reserved != 5 {
		t.Fatalf("decision %v and %v reserved, want 600 and 5", allowed, reserved)
	}
}
