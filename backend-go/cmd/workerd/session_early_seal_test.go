package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const parkedEpoch = 4

// parkedOwner is an owner Python parked: its epoch has Go work and Python asks for the receipts.
type parkedOwner struct {
	t       *testing.T
	store   *sessionstore.Store
	privacy sessionprivacy.Store
	pool    *pgxpool.Pool
	queue   *queue.Store
	flushed []session.IdempotencyKey
}

func newParkedOwner(t *testing.T) *parkedOwner {
	t.Helper()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	return &parkedOwner{t: t, store: store, privacy: privacy, pool: pool, queue: q}
}

func (p *parkedOwner) Initialize(_ context.Context, _ queue.Admitting, s session.Session) (session.Conversation, error) {
	return session.Conversation{ID: s.ID}, nil
}

func (p *parkedOwner) Flush(_ context.Context, _ queue.Admitting, _ session.Session, chunks []session.Chunk) error {
	for _, c := range chunks {
		p.flushed = append(p.flushed, c.Key)
	}
	return nil
}

func (p *parkedOwner) exec(sql string) {
	p.t.Helper()
	if _, err := p.pool.Exec(p.t.Context(), sql); err != nil {
		p.t.Fatal(err)
	}
}

func (p *parkedOwner) tenant(fn func(queue.Admitting) error) error {
	return p.queue.Tenant(p.t.Context(), "owner", func(sc *queue.Scope) error { return fn(sc.Admitting()) })
}

func parkedKey(capture float64) session.IdempotencyKey {
	return session.Key("owner", capture, sha256.Sum256([]byte("clip")))
}

func parkedContent(file string) string {
	return string(session.Key("owner", 1, sha256.Sum256([]byte(file))))
}

// admit uploads one second of audio as the file named by content.
func (p *parkedOwner) admit(epoch int64, file string, capture float64) (inserted bool, err error) {
	key := parkedKey(capture)
	err = p.tenant(func(a queue.Admitting) error {
		var admitErr error
		_, inserted, admitErr = p.store.AdmitUpload(p.t.Context(), a, key.UploadID(), []session.Chunk{{UID: "owner", Key: key,
			CaptureStart: capture, CaptureEnd: capture + 1, State: session.Pending, Route: session.GPU,
			Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}, Metadata: json.RawMessage(`{"engine_epoch":4}`)}},
			session.UploadDetails{Files: 1, Lane: "fresh", EngineEpoch: epoch, ContentID: parkedContent(file), Keys: []session.IdempotencyKey{key}})
		return admitErr
	})
	return inserted, err
}

func (p *parkedOwner) mustAdmit(epoch int64, file string, capture float64, want bool) {
	p.t.Helper()
	if inserted, err := p.admit(epoch, file, capture); err != nil || inserted != want {
		p.t.Fatalf("admit %s at epoch %d: inserted %t, want %t: %v", file, epoch, inserted, want, err)
	}
}

func (p *parkedOwner) claim(want float64) sessionstore.Lease {
	p.t.Helper()
	leases, err := p.store.Claim(p.t.Context(), session.GPU, 8, 100, time.Minute)
	if err != nil || len(leases) != 1 || leases[0].Chunk.CaptureStart != want {
		p.t.Fatalf("claim %v: %+v %v", want, leases, err)
	}
	return leases[0]
}

func (p *parkedOwner) settle(lease sessionstore.Lease) (changed bool) {
	p.t.Helper()
	err := p.tenant(func(a queue.Admitting) error {
		// A replay finds the grant spent, so only the first call may take it.
		_, settleErr := p.store.Authorize(p.t.Context(), a, lease.Chunk.Key, lease.Reservation())
		if settleErr != nil {
			return settleErr
		}
		changed, settleErr = p.store.Settle(p.t.Context(), a, lease.Chunk.Key, lease.Reservation(),
			session.Result{SpeechSeconds: 1, Payload: []byte(`{"speech_seconds":1}`)})
		return settleErr
	})
	if err != nil {
		p.t.Fatal(err)
	}
	return changed
}

// publish runs the pass that creates the conversation, the one that writes it, and one with nothing left.
func (p *parkedOwner) publish(id string) {
	p.t.Helper()
	for range 3 {
		if err := p.tenant(func(a queue.Admitting) error {
			return p.store.Publish(p.t.Context(), a, id, time.Now().Add(time.Hour), p)
		}); err != nil {
			p.t.Fatal(err)
		}
	}
}

func (p *parkedOwner) seal(body string) (int, string) {
	p.t.Helper()
	response := httptest.NewRecorder()
	sessionHTTP{store: p.store, queue: p.queue}.seal(response,
		httptest.NewRequestWithContext(p.t.Context(), http.MethodPost, "/internal/batch/session-seal", strings.NewReader(body)), "owner")
	return response.Code, strings.TrimSpace(response.Body.String())
}

func (p *parkedOwner) wantSeal(body string, status int, want string) {
	p.t.Helper()
	if code, got := p.seal(body); code != status || want != "" && got != want {
		p.t.Fatalf("seal %s = %d %s, want %d %s", body, code, got, status, want)
	}
}

func (p *parkedOwner) receiptJSON(file string, capture float64, cancelled string) string {
	return `{"content_id":"` + parkedContent(file) + `","handle":"` + parkedKey(capture).UploadID() + `","cancelled":` + cancelled + `}`
}

func (p *parkedOwner) speechSeconds() (seconds float64) {
	p.t.Helper()
	if err := p.pool.QueryRow(p.t.Context(), `SELECT speech_seconds FROM owner_usage WHERE uid='owner'`).Scan(&seconds); err != nil {
		p.t.Fatal(err)
	}
	return seconds
}

const (
	sealOld      = `{"epoch":4,"after":""}`
	sealEarly    = `{"epoch":4,"after":"","early":true}`
	sealNotReady = `{"drained":false,"epoch":4,"receipts":[],"version":1}`
	sealEmpty    = `{"drained":true,"epoch":4,"receipts":[],"version":1}`
)

// The owner goes back to Go at the next epoch while the old one still has a leased and a held chunk.
// Each recording is transcribed, metered and published once, in the session that already had it.
func TestEarlySealHandsOverReceiptsWhileTheEpochFinishes(t *testing.T) {
	p := newParkedOwner(t)
	p.mustAdmit(parkedEpoch, "leased", 100, true)
	leased := p.claim(100)
	p.mustAdmit(parkedEpoch, "held", 5000, true)
	p.exec(`UPDATE session_chunks SET ready_at='infinity',allowance_deadline=now()+interval '6 days' WHERE capture_start_s=5000`)

	// A caller that does not ask for the early form still waits for the drain.
	p.wantSeal(sealOld, http.StatusOK, sealNotReady)
	files := []string{p.receiptJSON("leased", 100, "false"), p.receiptJSON("held", 5000, "false")}
	last := parkedContent("held")
	if parkedContent("held") < parkedContent("leased") {
		slices.Reverse(files)
		last = parkedContent("leased")
	}
	page := `{"drained":true,"epoch":4,"receipts":[` + strings.Join(files, ",") + `],"version":1}`
	for range 2 { // a retry after a crash reads the same page
		p.wantSeal(sealEarly, http.StatusOK, page)
	}
	p.wantSeal(`{"epoch":4,"after":"`+last+`","early":true}`, http.StatusOK, sealEmpty)
	p.wantSeal(sealOld, http.StatusOK, sealNotReady)

	// A late upload cannot join the sealed epoch, so the page above stays complete.
	if _, err := p.admit(parkedEpoch, "late", 9000); !errors.Is(err, sessionstore.ErrEpochSealed) {
		t.Fatalf("late append: %v", err)
	}
	p.mustAdmit(parkedEpoch+1, "late", 9000, true)
	// The same audio inside another file is the same chunk: nothing is sent or metered again.
	p.mustAdmit(parkedEpoch+1, "rebundled", 100, false)
	p.mustAdmit(parkedEpoch+1, "rebundled held", 5000, false)

	// The old epoch's result lands once and publishes in its own session.
	if !p.settle(leased) || p.settle(leased) {
		t.Fatal("late result must land exactly once")
	}
	late := p.claim(9000)
	p.settle(late)
	p.publish(leased.Chunk.SessionID)
	p.publish(late.Chunk.SessionID)
	if want := []session.IdempotencyKey{parkedKey(100), parkedKey(9000)}; !slices.Equal(p.flushed, want) {
		t.Fatalf("published %v, want %v", p.flushed, want)
	}
	// Audio held before the move is released and finishes where it was.
	p.exec(`UPDATE session_chunks SET ready_at=now(),allowance_deadline=NULL WHERE capture_start_s=5000`)
	held := p.claim(5000)
	if !p.settle(held) {
		t.Fatal("held result was refused")
	}
	p.publish(held.Chunk.SessionID)
	if len(p.flushed) != 3 || p.flushed[2] != parkedKey(5000) || p.speechSeconds() != 3 {
		t.Fatalf("published %v, metered %v seconds", p.flushed, p.speechSeconds())
	}
	p.exec(`UPDATE sessions SET summary_at=now()`)
	p.wantSeal(sealOld, http.StatusOK, page) // the drained answer has the same receipts
}

func TestEarlySealKeepsPrivacyRefusals(t *testing.T) {
	refuse := func(notice sessionprivacy.Notice) func(*parkedOwner) {
		return func(p *parkedOwner) {
			notice.UID, notice.Revision, notice.Refused = "owner", time.Unix(1800000000, 0), true
			if err := p.privacy.Apply(p.t.Context(), notice); err != nil {
				p.t.Fatal(err)
			}
		}
	}
	purge := func(set string) func(*parkedOwner) {
		return func(p *parkedOwner) {
			p.exec(`INSERT INTO session_privacy_purges(uid,conversation_id) VALUES ('owner','deleted')`)
			p.exec(`UPDATE session_privacy_purges SET ` + set)
		}
	}
	for name, tc := range map[string]struct {
		change      func(*parkedOwner)
		old, early  int
		ready, seal bool
	}{
		"recording policy":       {refuse(sessionprivacy.Notice{PurgeStaging: true}), 503, 200, true, true},
		"deletion grace":         {refuse(sessionprivacy.Notice{}), 503, 503, false, false},
		"deleting":               {refuse(sessionprivacy.Notice{Deleting: true}), 503, 503, false, false},
		"purge pending":          {purge("wait_reason=NULL"), 200, 200, false, true},
		"purge on legal hold":    {purge("wait_reason='held'"), 200, 200, false, true},
		"purge of a live record": {purge("wait_reason='restore'"), 200, 200, true, true},
	} {
		t.Run(name, func(t *testing.T) {
			p := newParkedOwner(t)
			p.mustAdmit(parkedEpoch, "file", 100, true)
			tc.change(p)
			if code, _ := p.seal(sealOld); code != tc.old {
				t.Fatalf("old form = %d, want %d", code, tc.old)
			}
			code, body := p.seal(sealEarly)
			if code != tc.early || strings.Contains(body, p.receiptJSON("file", 100, "false")) != tc.ready ||
				code == http.StatusOK && !tc.ready && body != sealNotReady {
				t.Fatalf("early form = %d %s", code, body)
			}
			var sealed bool
			if err := p.pool.QueryRow(t.Context(), `SELECT EXISTS (SELECT FROM session_engine_seals)`).Scan(&sealed); err != nil || sealed != tc.seal {
				t.Fatalf("sealed %t, want %t: %v", sealed, tc.seal, err)
			}
			if tc.old == http.StatusServiceUnavailable {
				if _, err := p.admit(parkedEpoch+1, "next", 9000); !errors.Is(err, queue.ErrErased) {
					t.Fatalf("a refused owner was admitted: %v", err)
				}
			}
		})
	}
}

// A deletion that finishes before the receipts are handed over is reported with them.
func TestEarlySealReportsAFinishedDeletion(t *testing.T) {
	p := newParkedOwner(t)
	p.mustAdmit(parkedEpoch, "deleted", 100, true)
	var conversation string
	if err := p.pool.QueryRow(t.Context(), `SELECT session_id FROM sessions`).Scan(&conversation); err != nil {
		t.Fatal(err)
	}
	if err := p.privacy.EnqueueConversation(t.Context(), "owner", conversation); err != nil {
		t.Fatal(err)
	}
	p.wantSeal(sealEarly, http.StatusOK, sealNotReady)
	eraser := sessionprivacy.Eraser{
		Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
			return false, func(context.Context) error { return nil }, nil
		},
		Remove: func(context.Context, string, string) error { return nil },
	}
	if err := p.privacy.PurgeDue(t.Context(), eraser); err != nil {
		t.Fatal(err)
	}
	p.wantSeal(sealEarly, http.StatusOK, `{"drained":true,"epoch":4,"receipts":[`+p.receiptJSON("deleted", 100, "true")+`],"version":1}`)
	// The same audio in another file is still refused at the next epoch.
	if _, err := p.admit(parkedEpoch+1, "again", 100); !errors.Is(err, session.ErrDeleted) && !errors.Is(err, queue.ErrErased) {
		t.Fatalf("a deleted recording came back: %v", err)
	}
}

// A file the GPU failed in the sealed epoch says it can be retried, and the retry at the next epoch is
// transcribed once in the session it already had. Other failures do not offer a retry.
func TestAFailedFileIsRetriedAfterItsEpochIsSealed(t *testing.T) {
	p := newParkedOwner(t)
	p.store.SecondTranscriber = true
	p.store.ReadDeletion = func(context.Context, docstore.Live, []docstore.DeletionBinding) (bool, error) { return false, nil }
	p.mustAdmit(parkedEpoch, "failed", 100, true)
	key := parkedKey(100)
	status := func() (state string, reopenable bool) {
		t.Helper()
		request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, sessionStatusPath+key.UploadID(), http.NoBody)
		request.SetPathValue("handle", key.UploadID())
		request.Header.Set("X-Omi-Session-Replay", "1")
		response := httptest.NewRecorder()
		sessionHTTP{store: p.store, queue: p.queue}.status(response, request, "owner")
		var body struct {
			Status     string `json:"status"`
			Reopenable bool   `json:"reopenable"`
		}
		if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil || response.Code != http.StatusOK {
			t.Fatalf("status %d: %v", response.Code, err)
		}
		return body.Status, body.Reopenable
	}
	want := func(state string, reopenable bool) {
		t.Helper()
		if got, offered := status(); got != state || offered != reopenable {
			t.Fatalf("status %s reopenable %t, want %s %t", got, offered, state, reopenable)
		}
	}
	want("queued", false)
	p.wantSeal(sealEarly, http.StatusOK, `{"drained":true,"epoch":4,"receipts":[`+p.receiptJSON("failed", 100, "false")+`],"version":1}`)
	// The failure can come after the receipt was handed over.
	p.exec(`UPDATE session_chunks SET state='failed',settled_at=now()`)
	want("failed", false)
	p.exec(`UPDATE session_chunks SET settled_at=NULL`)
	want("failed", true)

	objects := &restagedObjects{}
	intake := session.Intake{Queue: p.queue, Store: p.store, Objects: objects}
	retry := func() bool {
		t.Helper()
		receipt, err := intake.AdmitUpload(t.Context(), "owner", []session.Audio{{Bytes: []byte("clip"), CaptureStart: 100,
			Duration: 1, Route: session.GPU, Metadata: json.RawMessage(`{"engine_epoch":5}`)}}, session.UploadDetails{Files: 1,
			Lane: "fresh", EngineEpoch: parkedEpoch + 1, ContentID: parkedContent("failed"), Keys: []session.IdempotencyKey{key}})
		if err != nil || receipt.Handle != key.UploadID() {
			t.Fatalf("retry: %+v %v", receipt, err)
		}
		return receipt.Inserted
	}
	if !retry() || retry() || objects.staged != 1 {
		t.Fatalf("retry must reopen the file once, staged %d", objects.staged)
	}
	want("queued", false)
	var chunks, sessions int
	if err := p.pool.QueryRow(t.Context(), `SELECT (SELECT count(*) FROM session_chunks),(SELECT count(*) FROM sessions)`).Scan(&chunks, &sessions); err != nil || chunks != 1 || sessions != 1 {
		t.Fatalf("%d chunks in %d sessions: %v", chunks, sessions, err)
	}
	p.wantSeal(`{"epoch":5,"after":"","early":true}`, http.StatusOK,
		`{"drained":true,"epoch":5,"receipts":[`+p.receiptJSON("failed", 100, "false")+`],"version":1}`)
}

func TestSealRejectsAMalformedEarlyRequest(t *testing.T) {
	p := newParkedOwner(t)
	for _, body := range []string{`{"epoch":4,"after":"","early":"yes"}`, `{"epoch":4,"after":"","soon":true}`} {
		p.wantSeal(body, http.StatusUnprocessableEntity, "")
	}
}
