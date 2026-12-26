package sessionstore

import (
	"crypto/sha256"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type heldFile struct {
	start, length float64
	month         string
}

// admitHold sends one file per request, as Python does: the last one completes the manifest.
func admitHold(t *testing.T, s *Store, uid, content string, files ...heldFile) {
	t.Helper()
	d := session.UploadDetails{Files: 1, Lane: "backfill", EngineEpoch: 1, ContentID: strings.Repeat(content, 64), Allowance: funded}
	for _, f := range files {
		d.Keys = append(d.Keys, session.Key(uid, f.start, sha256.Sum256([]byte("clip"))))
	}
	err := s.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		for i, f := range files {
			meta := fmt.Sprintf(`{"hold_content":%q,"hold_period":%q}`, d.ContentID, f.month)
			if _, _, err := s.AdmitUpload(t.Context(), sc.Admitting(), session.UploadHandle(d.Keys), []session.Chunk{{
				UID: uid, Key: d.Keys[i], CaptureStart: f.start, CaptureEnd: f.start + f.length, Metadata: []byte(meta),
				State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/clip", Generation: 1},
			}}, d); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
}

func change(t *testing.T, s *Store, sql string, args ...any) {
	t.Helper()
	if tag, err := s.pool.Exec(t.Context(), sql, args...); err != nil || tag.RowsAffected() == 0 {
		t.Fatalf("%s: %d rows, %v", sql, tag.RowsAffected(), err)
	}
}

// settledAgo moves every transcribed file of owner o into the past.
func settledAgo(t *testing.T, s *Store, ago time.Duration) {
	t.Helper()
	change(t, s, `UPDATE session_chunks SET settled_at=$1 WHERE uid='o' AND state='complete'`, awayFromTheEdge(time.Now()).Add(-ago))
}

func onCards(t *testing.T, s *Store) {
	t.Helper()
	change(t, s, `UPDATE sessions SET flushed=revision,dirty_since=NULL,conversation_id=COALESCE(conversation_id,'card-'||session_id) WHERE uid='o'`)
}

var thirtySeconds = session.Result{SpeechSeconds: 30, Payload: []byte(`{"speech_seconds":30}`)}

func TestAHoldPythonChargesWaitsWhole(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}, "other": {}})
	s.Plans.Clock = clock.System{}
	last, month := lastMonth(), thisMonth()
	admitHold(t, s, "o", "a", heldFile{1000, 100, last}, heldFile{5000, 100, last})
	waitingFor(t, s, "o", map[string]float64{last: 200})
	settleNext(t, s, "o", thirtySeconds)
	settledAgo(t, s, 9*time.Hour)
	onCards(t, s)
	waitingFor(t, s, "o", map[string]float64{last: 130}) // the other file is not transcribed
	if claims, err := s.Claim(t.Context(), session.GPU, 1, 7200, time.Minute); err != nil || len(claims) != 1 {
		t.Fatalf("claim = %v, %v", claims, err)
	}
	waitingFor(t, s, "o", map[string]float64{last: 130}) // a worker has it
	change(t, s, `UPDATE session_chunks SET state='pending',reservation=NULL,reserved_at=NULL,lease_until=NULL WHERE uid='o' AND state='reserved'`)
	settleNext(t, s, "o", thirtySeconds)
	settledAgo(t, s, 9*time.Hour)
	waitingFor(t, s, "o", map[string]float64{last: 60}) // the last one is on no card yet
	change(t, s, `UPDATE sessions SET flushed=revision,dirty_since=NULL,conversation_id=NULL WHERE uid='o'`)
	waitingFor(t, s, "o", map[string]float64{last: 60}) // and has no conversation
	onCards(t, s)
	settledAgo(t, s, 30*time.Minute)
	waitingFor(t, s, "o", map[string]float64{last: 60})
	settledAgo(t, s, waitingLate+30*time.Minute)
	waitingFor(t, s, "o", map[string]float64{})
	// Another hold, an ordinary file and another owner's hold with the same audio do not bring it back.
	admitHold(t, s, "o", "b", heldFile{9000, 7, last})
	admitWithMetadata(t, s, "o", 13000, 5, `{}`, funded)
	admitHold(t, s, "other", "a", heldFile{1000, 3, last}, heldFile{5000, 3, last})
	waitingFor(t, s, "o", map[string]float64{last: 7, month: 5})
	waitingFor(t, s, "other", map[string]float64{last: 6})
}

// Its card is deleted, its files are not removed yet: Python can still charge what is in the receipt.
func TestAHoldOfADeletedSessionWaits(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock = clock.System{}
	admitHold(t, s, "o", "a", heldFile{1000, 100, lastMonth()})
	settleNext(t, s, "o", thirtySeconds)
	onCards(t, s)
	settledAgo(t, s, 9*time.Hour)
	waitingFor(t, s, "o", map[string]float64{})
	change(t, s, `UPDATE sessions SET deleted_at=clock_timestamp() WHERE uid='o'`)
	waitingFor(t, s, "o", map[string]float64{lastMonth(): 30})
}

// A failed file is never charged, so it must not keep its hold in the answer for good.
func TestAHoldWithAFailedFileDoesNotWaitForever(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock = clock.System{}
	admitHold(t, s, "o", "a", heldFile{1000, 100, thisMonth()}, heldFile{5000, 100, thisMonth()})
	settleNext(t, s, "o", session.Result{Failed: true})
	settleNext(t, s, "o", thirtySeconds)
	onCards(t, s)
	waitingFor(t, s, "o", map[string]float64{thisMonth(): 30})
	change(t, s, `UPDATE session_chunks SET settled_at=$1 WHERE uid='o'`, awayFromTheEdge(time.Now()).Add(-9*time.Hour))
	waitingFor(t, s, "o", map[string]float64{})
	// Nor one whose result is gone: it can come on no card any more.
	change(t, s, `UPDATE session_chunks SET result=NULL WHERE uid='o' AND state='complete'`)
	change(t, s, `UPDATE sessions SET conversation_id=NULL WHERE uid='o'`)
	waitingFor(t, s, "o", map[string]float64{})
}

// The hold is charged when the file it shares with an ordinary upload is done. That file itself is
// charged like any other.
func TestAHoldWaitsForAFileAnotherUploadBrought(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock = clock.System{}
	last, month := lastMonth(), thisMonth()
	admitWithMetadata(t, s, "o", 5000, 100, `{}`, funded)
	change(t, s, `UPDATE session_chunks SET ready_at='infinity' WHERE uid='o'`)
	admitHold(t, s, "o", "a", heldFile{1000, 80, last}, heldFile{5000, 100, last})
	settleNext(t, s, "o", thirtySeconds)
	settledAgo(t, s, 9*time.Hour)
	onCards(t, s)
	waitingFor(t, s, "o", map[string]float64{last: 30, month: 100})
	change(t, s, `UPDATE session_chunks SET ready_at=clock_timestamp() WHERE uid='o' AND state='pending'`)
	settleNext(t, s, "o", thirtySeconds)
	settledAgo(t, s, 9*time.Hour)
	waitingFor(t, s, "o", map[string]float64{last: 30})
	onCards(t, s)
	waitingFor(t, s, "o", map[string]float64{})
}

// Python charges the whole hold to the latest month in it.
func TestAHoldSentOverTheEndOfAMonthWaitsInTheLaterOne(t *testing.T) {
	s := claimStore(t, map[string]map[string]any{"o": {}})
	s.Plans.Clock = clock.System{}
	last, month := lastMonth(), thisMonth()
	admitHold(t, s, "o", "a", heldFile{1000, 100, last}, heldFile{5000, 50, month})
	waitingFor(t, s, "o", map[string]float64{month: 150})
	// The seconds of a file deleted meanwhile are charged with the rest.
	change(t, s, `UPDATE session_external_receipts SET purged_hold_seconds=12 WHERE uid='o'`)
	waitingFor(t, s, "o", map[string]float64{month: 162})
	settleNext(t, s, "o", thirtySeconds)
	settleNext(t, s, "o", thirtySeconds)
	waitingFor(t, s, "o", map[string]float64{month: 72})
	onCards(t, s)
	settledAgo(t, s, 9*time.Hour)
	waitingFor(t, s, "o", map[string]float64{})
}
