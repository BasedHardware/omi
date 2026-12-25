package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

const audioFixtureResult = `{"audio_seconds":2,"speech_seconds":1,"words":[{"word":"hi","timestamp":[0,1]}],
	"diarization":{"turns":[{"start":0,"end":1,"speaker":"SPEAKER_00"}]}}`

type sessionAudioFixture struct {
	t    *testing.T
	pool *pgxpool.Pool
	q    *queue.Store
	s    *sessionstore.Store
	mux  *http.ServeMux
	now  time.Time
}

func newSessionAudioFixture(t *testing.T) sessionAudioFixture {
	t.Helper()
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	f := sessionAudioFixture{t: t, pool: pool, q: h.Store, s: sessionstore.New(pool, h.Store), mux: http.NewServeMux(), now: time.Now().Truncate(time.Microsecond)}
	if err := f.s.Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	if err := sessionprivacy.New(pool).Migrate(t.Context()); err != nil {
		t.Fatal(err)
	}
	sessionHTTP{queue: f.q, store: f.s, clock: clock.Fixed{T: f.now}, secret: []byte(strings.Repeat("s", 32))}.mount(f.mux)
	return f
}

func (f sessionAudioFixture) exec(sql string, args ...any) {
	f.t.Helper()
	if _, err := f.pool.Exec(f.t.Context(), sql, args...); err != nil {
		f.t.Fatal(err)
	}
}

type audioReply struct {
	Gone         bool                `json:"gone"`
	More         bool                `json:"more"`
	Saved        bool                `json:"saved"`
	Owned        bool                `json:"owned"`
	Conversation string              `json:"conversation_id"`
	Chunks       []sessionAudioChunk `json:"chunks"`
}

func (f sessionAudioFixture) call(uid, path, body string) (int, audioReply) {
	f.t.Helper()
	code, raw := f.raw(uid, path, body)
	var reply audioReply
	if code == http.StatusOK {
		if err := json.Unmarshal(raw, &reply); err != nil {
			f.t.Fatal(err)
		}
	}
	return code, reply
}

// raw posts one signed request as the owner.
func (f sessionAudioFixture) raw(uid, path, body string) (int, []byte) {
	f.t.Helper()
	encoded := base64.RawURLEncoding.EncodeToString([]byte(uid)) + ":" + strconv.FormatInt(f.now.Unix()+30, 10)
	mac := hmac.New(sha256.New, []byte(strings.Repeat("s", 32)))
	mac.Write([]byte(http.MethodPost + "\n" + path + "\n" + encoded))
	request := httptest.NewRequestWithContext(f.t.Context(), http.MethodPost, path, strings.NewReader(body))
	request.Header.Set("X-Omi-Session-Owner", encoded+"."+base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
	response := httptest.NewRecorder()
	f.mux.ServeHTTP(response, request)
	return response.Code, response.Body.Bytes()
}

// seed stores one published session per owner holding n transcribed chunks.
func (f sessionAudioFixture) seed(uid, id, conversation string, n int) {
	f.t.Helper()
	f.exec("INSERT INTO queue_tenants(uid) VALUES ($1) ON CONFLICT DO NOTHING", uid)
	f.exec(`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,revision,flushed,last_result_at)
		VALUES ($1,$2,$3,100,1000,3,3,now())`, uid, id, conversation)
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,metadata,result,speech_seconds)
		SELECT $1,encode(sha256(convert_to($2||i,'UTF8')),'hex'),$2,100+i*2,102+i*2,'complete',now(),'gs://bucket/'||$2||i,7,
			'{"privacy_generation":2,"source":"omi","language":"en"}',$3::jsonb,1 FROM generate_series(1,$4::int) i`, uid, id, audioFixtureResult, n)
}

func TestSessionAudioListsOnlyTheAskingOwnersSession(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 70)
	f.seed("owner", "bss_b", "conv-b", 1)
	f.seed("other", "bss_c", "conv-c", 1)
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at)
		VALUES ('owner',repeat('0',64),'bss_a',1,2,'failed',now())`)
	seen := map[string]bool{}
	after := ""
	for page := range 2 {
		code, reply := f.call("owner", sessionAudioPath, `{"session":"bss_a","after":"`+after+`"}`)
		if code != http.StatusOK || reply.Conversation != "conv-a" || reply.More != (page == 0) {
			t.Fatalf("page %d = %d %v", page, code, reply)
		}
		for _, chunk := range reply.Chunks {
			after = string(chunk.Key)
			if seen[after] || !strings.HasPrefix(chunk.Audio, "gs://bucket/bss_a") || chunk.Segments != 1 {
				t.Fatalf("chunk = %v", chunk)
			}
			seen[after] = true
		}
	}
	if len(seen) != 70 {
		t.Fatalf("listed %d chunks, want 70", len(seen))
	}
	for name, uid := range map[string]string{"another owner's session": "other", "an unknown owner": "nobody"} {
		if code, reply := f.call(uid, sessionAudioPath, `{"session":"bss_a"}`); code != http.StatusOK || !reply.Gone || len(reply.Chunks) != 0 {
			t.Fatalf("%s = %d %v", name, code, reply)
		}
	}
	f.exec("UPDATE sessions SET deleted_at=now() WHERE session_id='bss_a'")
	if _, reply := f.call("owner", sessionAudioPath, `{"session":"bss_a"}`); !reply.Gone {
		t.Fatal("a deleted session still listed its audio")
	}
	for _, body := range []string{`{}`, `{"session":"a/b"}`, `{"session":"a","after":"x"}`, `{"session":"a","uid":"other"}`} {
		if code, _ := f.call("owner", sessionAudioPath, body); code != http.StatusUnprocessableEntity {
			t.Fatalf("%s = %d", body, code)
		}
	}
}

func TestSessionAudioOwnsOnlyItsOwnTranscribedPieces(t *testing.T) {
	f := newSessionAudioFixture(t)
	states := sessionstore.AudioStates()
	f.seed("owner", "bss_a", "conv-a", len(states))
	keys := f.unsaved()
	for i, state := range states {
		f.settle(state, false, keys[i])
	}
	f.seed("owner", "bss_b", "conv-b", 1)
	f.seed("other", "bss_c", "conv-c", 1)
	keyOf := func(id string) (key string) {
		if err := f.pool.QueryRow(t.Context(), "SELECT chunk_key FROM session_chunks WHERE session_id=$1", id).Scan(&key); err != nil {
			t.Fatal(err)
		}
		return key
	}
	failed, blocked := strings.Repeat("0", 64), f.add(200, 3)
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at) VALUES ('owner',$1,'bss_a',1,2,'failed',now())`, failed)
	f.exec(`UPDATE session_chunks SET metadata=metadata||'{"phone_retry_blocked":true}' WHERE chunk_key=$1`, blocked)
	owned := func(uid string, keys ...string) bool {
		t.Helper()
		body, err := json.Marshal(map[string]any{"session": "bss_a", "keys": keys})
		if err != nil {
			t.Fatal(err)
		}
		code, reply := f.call(uid, sessionAudioOwnedPath, string(body))
		if code != http.StatusOK {
			t.Fatalf("owned = %d", code)
		}
		return reply.Owned
	}
	off := keys[slices.Index(states, "sync_off")]
	if owned("owner", off) || owned("owner", keys...) {
		t.Fatal("a piece from when the owner had cloud sync off counts as the session's own")
	}
	keys = slices.DeleteFunc(keys, func(key string) bool { return key == off })
	if !owned("owner", keys...) || !owned("owner", keys[0], keys[0]) {
		t.Fatal("a settled piece is not counted as the session's own")
	}
	for name, key := range map[string]string{
		"another session's": keyOf("bss_b"), "another owner's": keyOf("bss_c"), "an unknown": strings.Repeat("f", 64),
		"a failed": failed, "a blocked": blocked,
	} {
		if owned("owner", append([]string{key}, keys...)...) {
			t.Fatalf("%s piece passed as the session's own", name)
		}
	}
	if owned("other", keys...) || owned("nobody", keys...) {
		t.Fatal("another owner's question was answered with yes")
	}
	many := make([]string, 5000) // As many as Python asks about in one call.
	for i := range many {
		many[i] = keys[i%len(keys)]
	}
	if !owned("owner", many...) {
		t.Fatal("a full call was refused")
	}
	for _, body := range []string{`{"session":"bss_a"}`, `{"session":"bss_a","keys":["x"]}`, `{"session":"bss_a","keys":[],"after":""}`} {
		if code, _ := f.call("owner", sessionAudioOwnedPath, body); code != http.StatusUnprocessableEntity {
			t.Fatalf("%s = %d", body, code)
		}
	}
	f.exec("UPDATE sessions SET deleted_at=now() WHERE session_id='bss_a'")
	if owned("owner", keys...) {
		t.Fatal("a deleted session still owns pieces")
	}
}

// A phone retry that settled after its conversation closed was never published there, so its audio is not either.
func TestSessionAudioLeavesOutABlockedPhoneRetry(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	var blocked string
	if err := f.pool.QueryRow(t.Context(), `UPDATE session_chunks SET metadata=metadata||'{"phone_retry":true,"phone_retry_blocked":true}'
		WHERE capture_start_s=102 RETURNING chunk_key`).Scan(&blocked); err != nil {
		t.Fatal(err)
	}
	_, listed := f.call("owner", sessionAudioPath, `{"session":"bss_a"}`)
	if len(listed.Chunks) != 1 || string(listed.Chunks[0].Key) == blocked {
		t.Fatalf("listed = %v", listed.Chunks)
	}
}

func checkGauge(t *testing.T, gauge prometheus.Gauge, want float64) {
	t.Helper()
	var got dto.Metric
	if err := gauge.Write(&got); err != nil || got.GetGauge().GetValue() != want {
		t.Fatalf("gauge = %v %v, want %v", got.GetGauge().GetValue(), err, want)
	}
}

type flushOnly struct{ session.ConversationWriter }

func (flushOnly) Flush(context.Context, queue.Admitting, session.Session, []session.Chunk) error {
	return nil
}

type audioOffer func(queue.Admitting, sessionstore.AudioTarget)

func (f audioOffer) OfferAudio(_ context.Context, a queue.Admitting, t sessionstore.AudioTarget) {
	f(a, t)
}

// publish settles nothing: it publishes what the session holds as a new revision.
func (f sessionAudioFixture) publish(id string, revision int64) {
	f.t.Helper()
	f.exec("UPDATE sessions SET revision=$1,dirty_since=now()-interval '1 hour',last_result_at=now()-interval '1 hour' WHERE session_id=$2", revision, id)
	if err := f.q.Tenant(f.t.Context(), "owner", func(sc *queue.Scope) error {
		return f.s.Publish(f.t.Context(), sc.Admitting(), id, f.now, flushOnly{})
	}); err != nil {
		f.t.Fatal(err)
	}
}

// add settles one more transcribed piece, captured at start, in the given revision.
func (f sessionAudioFixture) add(start, revision int) string {
	f.t.Helper()
	key := strings.Repeat("a", 64)
	f.exec(`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,settled_at,object_uri,object_generation,metadata,result,speech_seconds,result_revision)
		VALUES ('owner',$1,'bss_a',$2::int,$2::int+2,'complete',now(),'gs://bucket/late',7,'{"privacy_generation":2,"source":"omi","language":"en"}',$3::jsonb,1,$4)`,
		key, start, audioFixtureResult, revision)
	return key
}

func (f sessionAudioFixture) unsaved() []string {
	f.t.Helper()
	code, reply := f.call("owner", sessionAudioPath, `{"session":"bss_a"}`)
	if code != http.StatusOK || reply.Gone {
		f.t.Fatalf("list = %d %v", code, reply)
	}
	keys := make([]string, len(reply.Chunks))
	for i, chunk := range reply.Chunks {
		keys[i] = string(chunk.Key)
	}
	return keys
}

func (f sessionAudioFixture) settle(state string, finished bool, keys ...string) {
	f.t.Helper()
	pieces := map[string][]string{}
	if len(keys) > 0 {
		pieces[state] = keys
	}
	body, err := json.Marshal(map[string]any{"session": "bss_a", "pieces": pieces, "finished": finished})
	if err != nil {
		f.t.Fatal(err)
	}
	if code, reply := f.call("owner", sessionAudioSavedPath, string(body)); code != http.StatusOK || !reply.Saved {
		f.t.Fatalf("settle %s = %d %v", state, code, reply)
	}
}

func (f sessionAudioFixture) slot() (retry *time.Time) {
	f.t.Helper()
	if err := f.pool.QueryRow(f.t.Context(), "SELECT audio_retry_at FROM sessions WHERE session_id='bss_a'").Scan(&retry); err != nil {
		f.t.Fatal(err)
	}
	return retry
}

// offers records each request, after checking that its revision has committed.
func (f sessionAudioFixture) offers() *[]sessionstore.AudioTarget {
	var sent []sessionstore.AudioTarget
	f.s.Audio = audioOffer(func(a queue.Admitting, target sessionstore.AudioTarget) {
		var flushed int64
		if err := f.pool.QueryRow(f.t.Context(), "SELECT flushed FROM sessions WHERE session_id=$1", target.ID).Scan(&flushed); err != nil || a.Err() != nil || flushed != target.Revision {
			f.t.Errorf("audio was requested before the revision committed: %d %v %+v", flushed, err, target)
		}
		sent = append(sent, target)
	})
	return &sent
}

func TestOneSaveIsOutAtATimeAndTheNextTakesWhatWasPublishedMeanwhile(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	sent := f.offers()
	f.publish("bss_a", 4)
	if len(*sent) != 1 || (*sent)[0].Revision != 4 || !(*sent)[0].Retry.IsZero() || f.slot() == nil {
		t.Fatalf("sent = %+v", *sent)
	}
	first := f.unsaved()
	// Three publications while the save runs ask for nothing.
	late := f.add(40, 5) // Captured before the first piece, finished after it.
	f.publish("bss_a", 5)
	f.publish("bss_a", 6)
	f.publish("bss_a", 7)
	if len(*sent) != 1 {
		t.Fatalf("a save was asked for while one was out: %+v", *sent)
	}
	f.settle("saved", true, first...)
	if len(*sent) != 2 || (*sent)[1].Revision != 7 || f.slot() == nil {
		t.Fatalf("the piece published meanwhile was not asked for: %+v", *sent)
	}
	if got := f.unsaved(); len(got) != 1 || got[0] != late {
		t.Fatalf("unsaved = %v, want only the late piece", got)
	}
	f.settle("saved", true, late)
	if len(*sent) != 2 || f.slot() != nil {
		t.Fatalf("a finished session still owes: %+v", *sent)
	}
	// A publication that brings no new piece asks for nothing.
	f.publish("bss_a", 8)
	if len(*sent) != 2 || f.slot() != nil {
		t.Fatalf("a revision without new audio was saved: %+v", *sent)
	}
}

func TestALostSaveFreesItsSlotByItself(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	runtime := &sessionRuntime{store: f.s, gpu: sessionGPU{queue: f.q}}
	runtime.audio = newAudioTasks(prometheus.NewRegistry(), nil)
	runtime.audio.on = true
	sent := 0
	runtime.audio.send = func(context.Context, docstore.Live, sessionstore.AudioTarget) error { sent++; return nil }
	f.s.Audio = runtime.audio
	tick := func() {
		t.Helper()
		if err := runtime.saveAudio(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	f.publish("bss_a", 4)
	tick()
	if sent != 1 || time.Until(*f.slot()) > sessionstore.AudioRetry {
		t.Fatalf("sent = %d", sent)
	}
	// The save recorded one piece and died.
	keys := f.unsaved()
	f.settle("saved", false, keys[0])
	if f.slot() == nil || sent != 1 {
		t.Fatal("an unfinished save freed the session")
	}
	expire := func() { f.exec("UPDATE sessions SET audio_retry_at=now()-interval '1 second'") }
	expire()
	tick()
	tick()
	if got := f.unsaved(); sent != 2 || len(got) != 1 || got[0] != keys[1] {
		t.Fatalf("sent = %d, unsaved = %v", sent, got)
	}
	// Without the timer, the next publication takes over an expired slot.
	expire()
	f.publish("bss_a", 5)
	if sent != 3 {
		t.Fatalf("sent = %d", sent)
	}
	for outcome, want := range map[string]float64{"first": 2, "retry": 1, "error": 0} {
		checkSessionFailures(t, runtime.audio.offered.WithLabelValues(outcome), want)
	}
}

func TestOnlySomeStatesAreLookedAtAgain(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", len(sessionstore.AudioStates()))
	sent := f.offers()
	keys := f.unsaved()
	want := map[string]bool{}
	for i, state := range sessionstore.AudioStates() {
		f.settle(state, false, keys[i])
		switch state {
		case "no_retained_text", "conflict", "row_sync_off", "unlisted_card":
			want[keys[i]] = true
		}
	}
	f.settle("", true)
	if len(*sent) != 0 || f.slot() != nil {
		t.Fatalf("settled pieces are asked for again: %+v", *sent)
	}
	if overdue, err := f.s.OverdueAudio(t.Context(), time.Now().Add(time.Hour)); err != nil || len(overdue) != 0 {
		t.Fatalf("overdue = %+v, %v", overdue, err)
	}
	got := f.unsaved()
	if len(got) != 4 || !want[got[0]] || !want[got[1]] || !want[got[2]] || !want[got[3]] {
		t.Fatalf("looked at again = %v, want %v", got, want)
	}
	// A late answer of an older save does not undo a saved piece, and a piece can become saved.
	f.settle("conflict", true, keys[0])
	f.settle("saved", true, got...)
	if left := f.unsaved(); len(left) != 0 {
		t.Fatalf("unsaved = %v", left)
	}
	if code, _ := f.call("owner", sessionAudioSavedPath, `{"session":"bss_a","pieces":{"lost":["x"]},"finished":true}`); code != http.StatusUnprocessableEntity {
		t.Fatalf("an unknown state = %d", code)
	}
}

func TestAPieceDueForErasureIsNotSavedOnceStorageIsOnAgain(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='bss_a'", f.now) // It already owed a save.
	for i, off := range []bool{true, false} {
		if err := sessionprivacy.New(f.pool).Apply(t.Context(), sessionprivacy.Notice{UID: "owner", Generation: int64(i + 1),
			Revision: time.Unix(int64(1000+i), 0), Refused: off, PurgeStaging: off}); err != nil {
			t.Fatal(err)
		}
	}
	if got := f.unsaved(); len(got) != 0 {
		t.Fatalf("a save is given pieces due for erasure: %v", got)
	}
	f.settle("", true)
	if f.slot() != nil {
		t.Fatal("pieces due for erasure keep their session owed")
	}
	sent := f.offers()
	f.publish("bss_a", 4)
	if len(*sent) != 0 || f.slot() != nil {
		t.Fatalf("a save is asked for with nothing to save: %+v", *sent)
	}
	key := f.add(200, 5) // Recorded since storage is on again.
	f.publish("bss_a", 5)
	if got := f.unsaved(); len(*sent) != 1 || !slices.Equal(got, []string{key}) {
		t.Fatalf("sent = %+v, unsaved = %v, want only %s", *sent, got, key)
	}
}

func TestAnUnpublishedPieceIsNotListed(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	key := f.add(200, 4) // Settled after revision 3 was published.
	if got := f.unsaved(); len(got) != 1 || got[0] == key {
		t.Fatalf("unsaved = %v", got)
	}
	f.publish("bss_a", 4)
	if got := f.unsaved(); len(got) != 2 {
		t.Fatalf("unsaved = %v", got)
	}
}

func TestSwitchedOffPiecesStayOwedUntilItIsOnAgain(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	f.seed("owner", "bss_deleted", "conv-deleted", 1)
	runtime := &sessionRuntime{store: f.s, gpu: sessionGPU{queue: f.q}}
	var sent []sessionstore.AudioTarget
	runtime.audio = newAudioTasks(prometheus.NewRegistry(), func(_ context.Context, _ docstore.Live, target sessionstore.AudioTarget) error {
		sent = append(sent, target)
		return nil
	})
	f.publish("bss_a", 4)
	f.publish("bss_deleted", 4)
	f.exec("UPDATE sessions SET deleted_at=now() WHERE session_id='bss_deleted'")
	tick := func() {
		t.Helper()
		if err := runtime.saveAudio(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	tick()
	if len(sent) != 0 || f.slot() == nil {
		t.Fatalf("switched off: sent = %+v", sent)
	}
	checkGauge(t, runtime.audio.owed, 1)
	runtime.audio.on, f.s.Audio = true, runtime.audio
	tick()
	if len(sent) != 1 || sent[0].ID != "bss_a" || sent[0].Revision != 4 {
		t.Fatalf("switched on: sent = %+v", sent)
	}
	f.settle("saved", true, f.unsaved()...)
	tick()
	checkGauge(t, runtime.audio.owed, 0)
}
