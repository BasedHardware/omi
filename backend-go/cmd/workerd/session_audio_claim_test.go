package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

type audioRoutes struct {
	*http.ServeMux
	patterns []string
}

func (m *audioRoutes) Handle(pattern string, h http.Handler) {
	m.patterns = append(m.patterns, pattern)
	m.ServeMux.Handle(pattern, h)
}

func (m *audioRoutes) HandleFunc(pattern string, h func(http.ResponseWriter, *http.Request)) {
	m.Handle(pattern, http.HandlerFunc(h))
}

func audioRequest(m http.Handler, key []byte, method, path, subject, body string) *httptest.ResponseRecorder {
	r := httptest.NewRequestWithContext(context.Background(), method, path, strings.NewReader(body))
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte(method + "\n" + path + "\n" + subject))
	r.Header.Set("X-Omi-Session-Owner", subject+"."+base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
	w := httptest.NewRecorder()
	m.ServeHTTP(w, r)
	return w
}

func TestAudioSaverRoutes(t *testing.T) {
	now := time.Unix(100, 0)
	s := sessionHTTP{secret: []byte(strings.Repeat("e", 32)), saverKey: []byte(strings.Repeat("s", 32)), clock: clock.Fixed{T: now}, audioList: testAudioList(t, now)}
	routes := &audioRoutes{ServeMux: http.NewServeMux()}
	s.mount(routes)
	auth := batchComputeEndpoint{}
	auth.mount(routes)
	registerSessionPrivacy(routes, auth, sessionprivacy.Store{})
	registerRecordRetention(routes, auth, nil)
	allowed := map[string]bool{sessionAudioPath: true, sessionAudioOwnedPath: true, sessionAudioSavedPath: true, sessionAudioClaimPath: true}
	for _, pattern := range routes.patterns {
		method, path, _ := strings.Cut(pattern, " ")
		path, _, _ = strings.Cut(path, "{")
		if strings.HasSuffix(path, "/") {
			path += "example"
		}
		owner := "dQ:130"
		if path == sessionAdmissionPath {
			owner += ":platform"
		}
		for _, subject := range []string{owner, ":130"} {
			want := http.StatusUnauthorized
			if allowed[path] && (path == sessionAudioClaimPath) == (subject == ":130") {
				want = http.StatusUnprocessableEntity
			}
			if got := audioRequest(routes, s.saverKey, method, path, subject, "{}").Code; got != want {
				t.Errorf("%s subject %s: status %d want %d", pattern, subject, got, want)
			}
		}
		delete(allowed, path)
	}
	if len(allowed) != 0 {
		t.Fatalf("missing routes %v", allowed)
	}
	for _, subject := range []string{"x130", ":99", ":161", "dQ:130", ":130:platform"} {
		if got := audioRequest(routes, s.saverKey, "POST", sessionAudioClaimPath, subject, `{"limit":1}`).Code; got != 401 {
			t.Fatal(subject, got)
		}
	}
	if got := audioRequest(routes, s.secret, "POST", sessionAudioClaimPath, ":130", `{"limit":1}`).Code; got != 401 {
		t.Fatal("edge claimed", got)
	}
	for _, limit := range []string{"0", "-1", "65"} {
		if got := audioRequest(routes, s.saverKey, "POST", sessionAudioClaimPath, ":130", `{"limit":`+limit+"}").Code; got != 422 {
			t.Fatal(limit, got)
		}
	}
}

// Off and on, workerd reads no leave-out list. A saver still at work may ask, gets nothing, and changes nothing.
func TestAudioSaverWithoutAList(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now)
	f.s.Audio = audioOffer(func(queue.Admitting, sessionstore.AudioTarget) { t.Error("asked Python for a save") })
	edge, saver := []byte(strings.Repeat("e", 32)), []byte(strings.Repeat("s", 32))
	mux := http.NewServeMux()
	sessionHTTP{store: f.s, queue: f.q, secret: edge, saverKey: saver, clock: clock.Fixed{T: f.now}}.mount(mux)
	expires := ":" + strconv.FormatInt(f.now.Unix()+30, 10)
	owner := base64.RawURLEncoding.EncodeToString([]byte("owner")) + expires
	keys, err := json.Marshal(f.unsaved())
	if err != nil {
		t.Fatal(err)
	}
	for _, call := range []struct{ path, body string }{
		{sessionAudioPath, `{"session":"bss_a"}`},
		{sessionAudioOwnedPath, `{"session":"bss_a","keys":` + string(keys) + `}`},
		{sessionAudioSavedPath, `{"session":"bss_a","pieces":{"saved":` + string(keys) + `},"finished":true}`},
		{sessionAudioSavedPath, `{"session":"bss_a","pieces":{},"finished":false,"hand_back":true}`},
	} {
		if w := audioRequest(mux, saver, "POST", call.path, owner, call.body); w.Code != http.StatusUnauthorized {
			t.Errorf("saver on %s = %d %s", call.path, w.Code, w.Body)
		}
	}
	if got := f.slot(); len(f.unsaved()) != 2 || got == nil || !got.Equal(f.now) {
		t.Fatalf("unsaved = %d, slot = %v", len(f.unsaved()), got)
	}
	if w := audioRequest(mux, saver, "POST", sessionAudioClaimPath, expires, `{"limit":64}`); w.Code != 200 || !strings.Contains(w.Body.String(), `"sessions":[]`) {
		t.Fatal("claim", w.Code, w.Body)
	}
	if w := audioRequest(mux, edge, "POST", sessionAudioPath, owner, `{"session":"bss_a"}`); w.Code != 200 || !strings.Contains(w.Body.String(), `"conversation_id":"conv-a"`) {
		t.Fatal("Python", w.Code, w.Body)
	}
}

func TestAudioSaverConfig(t *testing.T) {
	for _, tc := range []struct {
		mode, key         string
		valid, send, pull bool
	}{
		{"", "", true, true, false}, {"off", "", true, false, false}, {"pull", strings.Repeat("x", 32), false, false, false}, {"pull_listed", "", false, false, false},
		{"pull_listed", preflightEdgeKey, false, false, false}, {"pull_listed", "short", false, false, false},
		{"pull_listed", strings.Repeat("x", 32), true, false, true}, {"on", strings.Repeat("x", 32), true, true, false},
	} {
		env := preflightFullEnv()
		env["GO_BATCH_AUDIO_SAVER_KEY"] = tc.key
		env["GO_BATCH_SAVE_SESSION_AUDIO"] = tc.mode
		var s sessionConfig
		err := s.read(envLookup(env))
		if (err == nil) != tc.valid || s.saveAudio != tc.send || s.pullAudio != tc.pull && tc.valid {
			t.Fatalf("mode %q: send=%t pull=%t err=%v", tc.mode, s.saveAudio, s.pullAudio, err)
		}
	}
}

func TestAudioClaimsDisjoint(t *testing.T) {
	f := newSessionAudioFixture(t)
	for _, id := range []string{"first", "second", "later", "gone"} {
		f.seed("owner", id, id, 1)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='later'", f.now.Add(time.Minute))
	f.exec("UPDATE sessions SET deleted_at=$1 WHERE session_id='gone'", f.now)
	s := sessionHTTP{store: f.s, clock: clock.Fixed{T: f.now}, audioList: testAudioList(t, f.now), saverKey: []byte(strings.Repeat("s", 32))}
	mux := http.NewServeMux()
	s.mount(mux)
	take := func() *httptest.ResponseRecorder {
		return audioRequest(mux, s.saverKey, "POST", sessionAudioClaimPath, ":"+strconv.FormatInt(f.now.Unix()+30, 10), `{"limit":1}`)
	}
	responses := make(chan *httptest.ResponseRecorder, 2)
	for range 2 {
		go func() { responses <- take() }()
	}
	remaining := map[string]bool{"first": true, "second": true}
	for range 2 {
		w := <-responses
		var reply struct {
			Sessions []struct {
				UID     string `json:"uid"`
				Session string `json:"session"`
			} `json:"sessions"`
		}
		if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &reply) != nil || len(reply.Sessions) != 1 || reply.Sessions[0].UID != "owner" || !remaining[reply.Sessions[0].Session] {
			t.Fatal(w.Code, w.Body.String())
		}
		delete(remaining, reply.Sessions[0].Session)
	}
	var n int
	if err := f.pool.QueryRow(t.Context(), "SELECT count(*) FROM sessions WHERE audio_retry_at=$1", f.now.Add(15*time.Minute)).Scan(&n); err != nil || n != 2 {
		t.Fatal(n, err)
	}
}

func TestAudioClaimSkipsLockedOldest(t *testing.T) {
	f := newSessionAudioFixture(t)
	for _, id := range []string{"first", "second", "third"} {
		f.seed("owner", id, id, 1)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='first'", f.now.Add(-time.Hour))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='second'", f.now.Add(-time.Minute))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='third'", f.now)
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if rollbackErr := tx.Rollback(t.Context()); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	}()
	if _, err = tx.Exec(t.Context(), "SELECT FROM sessions WHERE session_id='first' FOR UPDATE"); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	claims, err := f.s.ClaimAudio(ctx, f.now, 1, testAudioExclusions())
	if err != nil || len(claims) != 1 || claims[0].ID != "second" {
		t.Fatal(claims, err)
	}
}

// Days that went unsaved must not hold back new recordings, nor wait until there are none.
func TestAudioClaimSharesABatchBetweenNewAndOldest(t *testing.T) {
	f := newSessionAudioFixture(t)
	for i := range 8 {
		old, recent := "old"+strconv.Itoa(i), "new"+strconv.Itoa(i)
		f.seed("owner", old, old, 1)
		f.seed("owner", recent, recent, 1)
		f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1 WHERE session_id=$2", f.now.Add(time.Duration(i-96)*time.Hour), old)
		f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1 WHERE session_id=$2", f.now.Add(time.Duration(i-12)*time.Hour), recent)
	}
	// Claimed today and left unfinished, an old recording is still old.
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='old0'", f.now.Add(-20*time.Hour))
	for _, want := range []string{
		"new0 new1 new2 new3 new4 new5 old1 old2",
		"new6 new7 old0 old3 old4 old5 old6 old7", // Too few new ones: their places are not wasted.
		"",
	} {
		claims, err := f.s.ClaimAudio(t.Context(), f.now, 8, testAudioExclusions())
		if err != nil {
			t.Fatal(err)
		}
		ids := make([]string, 0, len(claims))
		for _, claim := range claims {
			ids = append(ids, claim.ID)
		}
		slices.Sort(ids)
		if got := strings.Join(ids, " "); got != want {
			t.Fatalf("claimed %q, want %q", got, want)
		}
	}
}

// The saver may not list the raw audio of a live or merged recording, so it hands the finished pieces back.
func TestAudioPullAsksPythonOnlyForWhatIsHandedBack(t *testing.T) {
	s := newListedSaver(t)
	replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("u", "other")))
	f := s.sessionAudioFixture
	f.seed("owner", "bss_a", "conv-a", 2)
	var sent []sessionstore.AudioTarget
	f.s.Audio = audioOffer(func(_ queue.Admitting, target sessionstore.AudioTarget) { sent = append(sent, target) })
	f.publish("bss_a", 4)
	// A partial save leaves the rest to the next claim.
	f.settle("saved", true, f.unsaved()[0])
	if len(sent) != 0 || f.slot() == nil || f.slot().After(f.now) {
		t.Fatalf("sent = %+v, slot = %v", sent, f.slot())
	}
	f.settle("saved", false, f.unsaved()...)
	body := `{"session":"bss_a","pieces":{},"finished":false,"hand_back":true}`
	if code, reply := f.call("owner", sessionAudioSavedPath, body); code != http.StatusOK || !reply.Saved {
		t.Fatalf("hand back = %d %+v", code, reply)
	}
	if len(sent) != 1 || sent[0].ID != "bss_a" || sent[0].Revision != 4 || sent[0].Retry.IsZero() || !f.slot().After(f.now) {
		t.Fatalf("handed back = %+v, slot = %v", sent, f.slot())
	}
	// Python finishes it, although no piece is left. A late second hand-back asks for nothing.
	f.settle("saved", true)
	if code, reply := f.call("owner", sessionAudioSavedPath, body); code != http.StatusOK || reply.Saved || f.slot() != nil || len(sent) != 1 {
		t.Fatalf("finished session: %d %+v, slot = %v, sent = %d", code, reply, f.slot(), len(sent))
	}
}

func TestAudioPromotion(t *testing.T) {
	f := newSessionAudioFixture(t)
	ctx := t.Context()
	before := f.now.Add(-9 * 24 * time.Hour)
	old := before.Add(-time.Hour)
	for _, id := range []string{"old", "legacy", "held", "leased", "saved", "gone", "earlier", "edge", "absent"} {
		f.seed("owner", id, id, 2)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2", f.now, before)
	f.exec("UPDATE sessions SET deleted_at=$1 WHERE session_id='gone'", f.now)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='leased'", f.now.Add(time.Minute))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='earlier'", old.Add(-time.Hour))
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE capture_start_s=104", old.UnixMicro())
	f.exec("UPDATE session_chunks SET object_generation=7,received_at=$1 WHERE session_id='legacy'", old.Add(-time.Minute))
	f.exec("UPDATE session_chunks SET object_generation=$1,received_at=$2 WHERE session_id='edge'", before.UnixMicro(), old)
	f.exec("UPDATE session_chunks SET object_generation=NULL,object_uri=NULL WHERE session_id='absent'")
	f.exec("UPDATE session_chunks SET metadata='{\"held_copy\":true}' WHERE session_id='held'")
	f.exec("UPDATE session_chunks SET audio_state='saved' WHERE session_id='saved'")
	for _, want := range []int64{2, 0} {
		if n, err := f.s.PromoteExpiringAudio(ctx, f.now, before, testAudioExclusions()); err != nil || n != want {
			t.Fatalf("promoted %d want %d: %v", n, want, err)
		}
	}
	for _, want := range []string{"earlier", "legacy", "old"} {
		claims, err := f.s.ClaimAudio(ctx, f.now, 1, testAudioExclusions())
		if err != nil || len(claims) != 1 || claims[0].ID != want {
			t.Fatal(want, claims, err)
		}
	}
	if n, err := f.s.PromoteExpiringAudio(ctx, f.now.Add(sessionstore.AudioRetry), before, testAudioExclusions()); err != nil || n != 4 {
		t.Fatalf("promoted after lease expiry = %d: %v", n, err)
	}
	if n, err := f.s.PromoteExpiringAudio(ctx, f.now, before, sessionstore.AudioLeaveOut{}); err == nil || n != 0 {
		t.Fatalf("promoted %d without a list: %v", n, err)
	}
}

// What the saver may not claim is not moved to the front, where every claim would check it first.
func TestAudioPromotionLeavesOutWhatNoClaimTakes(t *testing.T) {
	f := newSessionAudioFixture(t)
	for id, uid := range map[string]string{"listed-owner": "excluded", "listed-session": "owner", "listed-card": "owner", "refused": "refused", "allowed": "owner"} {
		f.seed(uid, id, "conv-"+id, 1)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1", f.now)
	f.exec("UPDATE sessions SET conversation_id=NULL WHERE session_id='listed-session'")
	f.exec("UPDATE session_chunks SET object_generation=$1", f.now.Add(-10*24*time.Hour).UnixMicro())
	f.exec("INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting) VALUES ('refused',now(),1,'token',true,false)")
	digest := func(key string) []byte { sum := sha256.Sum256([]byte(key)); return sum[:] }
	list := sessionstore.AudioLeaveOut{Owners: [][]byte{digest("excluded")}, Recordings: [][]byte{digest("owner/listed-session"), digest("owner/conv-listed-card")}}
	if n, err := f.s.PromoteExpiringAudio(t.Context(), f.now, f.now.Add(-audioPromotionAge), list); err != nil || n != 1 {
		t.Fatalf("promoted %d: %v", n, err)
	}
	rows, err := f.pool.Query(t.Context(), "SELECT session_id FROM sessions WHERE audio_retry_at<$1", f.now)
	if err != nil {
		t.Fatal(err)
	}
	if moved, err := pgx.CollectRows(rows, pgx.RowTo[string]); err != nil || len(moved) != 1 || moved[0] != "allowed" {
		t.Fatal(moved, err)
	}
}

func TestAudioPromotionRechecksLease(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "one", "one", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now)
	f.exec("UPDATE session_chunks SET object_generation=$1", f.now.Add(-12*24*time.Hour).UnixMicro())
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()
	tx, err := f.pool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		if e := tx.Rollback(t.Context()); e != nil && !errors.Is(e, pgx.ErrTxClosed) {
			t.Error(e)
		}
	}()
	if _, err = tx.Exec(ctx, "UPDATE sessions SET audio_retry_at=$1", f.now.Add(sessionstore.AudioRetry)); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	go func() {
		_, passErr := f.s.PromoteExpiringAudio(ctx, f.now, f.now.Add(-audioPromotionAge), testAudioExclusions())
		done <- passErr
	}()
	for {
		var waiting bool
		if err = f.pool.QueryRow(ctx, "SELECT EXISTS(SELECT FROM pg_locks WHERE NOT granted AND $1=ANY(pg_blocking_pids(pid)))", int(tx.Conn().PgConn().PID())).Scan(&waiting); err != nil {
			t.Fatal(err)
		}
		if waiting {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	if err = tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	if err = <-done; err != nil {
		t.Fatal(err)
	}
	if claims, claimErr := f.s.ClaimAudio(ctx, f.now, 1, testAudioExclusions()); claimErr != nil || len(claims) != 0 {
		t.Fatal(claims, claimErr)
	}
}

func TestAudioPromotionLeaderAndCounters(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "old", "old", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now)
	f.exec("UPDATE session_chunks SET object_generation=$1", f.now.Add(-10*24*time.Hour).UnixMicro())
	ctx := t.Context()
	dsn := f.pool.Config().ConnString()
	a, b := &leader{dsn: dsn}, &leader{dsn: dsn}
	defer a.Close(ctx)
	defer b.Close(ctx)
	reg := prometheus.NewRegistry()
	s := sessionRuntime{store: f.s, ages: newAgeCollector(f.s, b, 3), audio: newAudioTasks(reg, nil)}
	s.ages.now = func() time.Time { return f.now }
	s.audioList = testAudioList(t, f.now)
	if !a.Acquire(ctx) || s.promoteAudio(ctx) != nil {
		t.Fatal("leader setup")
	}
	if !strings.Contains(scrape(t, metricsHandler(reg)), "omi_go_batch_session_audio_promoted_total 0") {
		t.Fatal("follower promoted")
	}
	a.Close(ctx)
	fresh := audioFile(f.now, audioEntry("u", "other-owner"))
	replaceAudioFile(t, s.audioList.path, audioFile(f.now.Add(-37*time.Hour), audioEntry("u", "other-owner")))
	if err := s.promoteAudio(ctx); err != nil || strings.Contains(scrape(t, metricsHandler(reg)), "omi_go_batch_session_audio_promoted_total 1") {
		t.Fatal("promoted with a stale list", err)
	}
	replaceAudioFile(t, s.audioList.path, fresh)
	if err := s.promoteAudio(ctx); err != nil {
		t.Fatal(err)
	}
	f.exec("ALTER TABLE session_chunks RENAME COLUMN object_generation TO unavailable")
	if s.promoteAudio(ctx) == nil {
		t.Fatal("wanted a failed pass")
	}
	body := scrape(t, metricsHandler(reg))
	if !strings.Contains(body, "omi_go_batch_session_audio_promoted_total 1") || !strings.Contains(body, "omi_go_batch_session_audio_promotion_failures_total 1") {
		t.Fatal(body)
	}
	if claims, err := f.s.ClaimAudio(ctx, f.now, 1, testAudioExclusions()); err != nil || len(claims) != 1 {
		t.Fatal(claims, err)
	}
}

func TestAudioPromotionPreservesFreshShare(t *testing.T) {
	f := newSessionAudioFixture(t)
	for i := range 128 {
		id := strconv.Itoa(i)
		f.seed("owner", id, id, 1)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1", f.now)
	old := f.now.Add(-10 * 24 * time.Hour)
	f.exec("UPDATE sessions SET last_result_at=$1 WHERE session_id::int<64", old)
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id::int<64", old.UnixMicro())
	if n, err := f.s.PromoteExpiringAudio(t.Context(), f.now, f.now.Add(-audioPromotionAge), testAudioExclusions()); err != nil || n != 64 {
		t.Fatal(n, err)
	}
	claims, err := f.s.ClaimAudio(t.Context(), f.now, 64, testAudioExclusions())
	if err != nil || len(claims) != 64 {
		t.Fatal(len(claims), err)
	}
	fresh := 0
	for _, claim := range claims {
		if claim.Published.Equal(f.now) {
			fresh++
		}
	}
	if fresh != 48 {
		t.Fatalf("fresh = %d, want 48", fresh)
	}
}
