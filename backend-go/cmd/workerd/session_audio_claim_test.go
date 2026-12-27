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
	s := sessionHTTP{secret: []byte(strings.Repeat("e", 32)), saverKey: []byte(strings.Repeat("s", 32)), clock: clock.Fixed{T: now}, pullAudio: true, audioList: testAudioList(t, now)}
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

// Off, the saver's key opens nothing, and with the file workerd still checks it for what was handed out before.
func TestAudioSaverSwitchedOff(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	f.seed("other-owner", "bss_listed", "conv-listed", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1", f.now)
	keys, err := json.Marshal(f.unsaved())
	if err != nil {
		t.Fatal(err)
	}
	var listedKey string
	if err := f.pool.QueryRow(t.Context(), "SELECT chunk_key FROM session_chunks WHERE session_id='bss_listed'").Scan(&listedKey); err != nil {
		t.Fatal(err)
	}
	f.s.Audio = audioOffer(func(queue.Admitting, sessionstore.AudioTarget) { t.Error("asked Python for a save") })
	edge, saver := []byte(strings.Repeat("e", 32)), []byte(strings.Repeat("s", 32))
	list := testAudioList(t, f.now)
	expires := ":" + strconv.FormatInt(f.now.Unix()+30, 10)
	subject := func(uid string) string { return base64.RawURLEncoding.EncodeToString([]byte(uid)) + expires }
	page := `{"session":"bss_a"}`
	settle := `{"session":"bss_a","pieces":{"saved":` + string(keys) + `},"finished":true}`
	for _, file := range []*audioList{nil, list} {
		mux := http.NewServeMux()
		sessionHTTP{store: f.s, queue: f.q, secret: edge, saverKey: saver, clock: clock.Fixed{T: f.now}, audioList: file}.mount(mux)
		for _, call := range []struct{ path, body string }{
			{sessionAudioPath, page}, {sessionAudioOwnedPath, `{"session":"bss_a","keys":` + string(keys) + `}`},
			{sessionAudioSavedPath, settle}, {sessionAudioSavedPath, `{"session":"bss_a","pieces":{},"finished":false,"hand_back":true}`},
		} {
			if w := audioRequest(mux, saver, "POST", call.path, subject("owner"), call.body); w.Code != http.StatusUnauthorized {
				t.Errorf("saver on %s = %d %s", call.path, w.Code, w.Body)
			}
		}
		if w := audioRequest(mux, saver, "POST", sessionAudioClaimPath, expires, `{"limit":64}`); w.Code != 200 || !strings.Contains(w.Body.String(), `"sessions":[]`) {
			t.Fatal("claim", w.Code, w.Body)
		}
		if w := audioRequest(mux, edge, "POST", sessionAudioPath, subject("owner"), page); w.Code != 200 || !strings.Contains(w.Body.String(), `"conversation_id":"conv-a"`) {
			t.Fatal("Python", w.Code, w.Body)
		}
	}
	if got := f.slot(); len(f.unsaved()) != 2 || got == nil || !got.Equal(f.now) {
		t.Fatalf("unsaved = %d, slot = %v", len(f.unsaved()), got)
	}
	mux := http.NewServeMux()
	sessionHTTP{store: f.s, queue: f.q, secret: edge, clock: clock.Fixed{T: f.now}, audioList: list}.mount(mux)
	if w := audioRequest(mux, edge, "POST", sessionAudioPath, subject("other-owner"), `{"session":"bss_listed"}`); w.Code != 200 || !strings.Contains(w.Body.String(), `"gone":true`) {
		t.Fatal("listed page", w.Code, w.Body)
	}
	if w := audioRequest(mux, edge, "POST", sessionAudioSavedPath, subject("other-owner"), `{"session":"bss_listed","pieces":{"saved":["`+listedKey+`"]},"finished":true}`); w.Code != 200 || !strings.Contains(w.Body.String(), `"saved":false`) {
		t.Fatal("listed settlement", w.Code, w.Body)
	}
	replaceAudioFile(t, list.path, "damaged")
	for n, call := range []struct{ path, body string }{{sessionAudioPath, page}, {sessionAudioSavedPath, settle}, {sessionAudioSavedPath, `{"session":"bss_a","pieces":{},"finished":false,"hand_back":true}`}} {
		if w := audioRequest(mux, edge, "POST", call.path, subject("owner"), call.body); w.Code != http.StatusServiceUnavailable || strings.Count(w.Body.String(), "version") != 1 {
			t.Errorf("%s with a damaged list = %d %s", call.path, w.Code, w.Body)
		}
		checkSessionFailures(t, list.refused.WithLabelValues("format"), float64(n+1))
	}
	if got := f.slot(); len(f.unsaved()) != 2 || got == nil || !got.Equal(f.now) {
		t.Fatalf("with a damaged list: unsaved = %d, slot = %v", len(f.unsaved()), got)
	}
}

func TestAudioSaverConfig(t *testing.T) {
	const file = "/var/run/workerd-audio/entries"
	for _, tc := range []struct {
		mode, key, file   string
		valid, send, pull bool
	}{
		{"", "", "", true, true, false}, {"off", "", "", true, false, false}, {"pull", strings.Repeat("x", 32), "", false, false, false}, {"pull_listed", "", "", false, false, false},
		{"pull_listed", preflightEdgeKey, "", false, false, false}, {"pull_listed", "short", "", false, false, false},
		{"pull_listed", strings.Repeat("x", 32), file, true, false, true}, {"on", strings.Repeat("x", 32), "", true, true, false},
		{"off", "", file, true, false, false}, {"on", "", file, false, true, false}, {"", "", file, false, true, false},
	} {
		env := preflightFullEnv()
		env["GO_BATCH_AUDIO_SAVER_KEY"] = tc.key
		env["GO_BATCH_SAVE_SESSION_AUDIO"] = tc.mode
		env["GO_BATCH_AUDIO_LEAVE_OUT_FILE"] = tc.file
		var s sessionConfig
		err := s.read(envLookup(env))
		if (err == nil) != tc.valid || s.saveAudio != tc.send || tc.valid && (s.pullAudio != tc.pull || s.audioLeaveOutFile != tc.file) {
			t.Fatalf("mode %q file %q: send=%t pull=%t err=%v", tc.mode, tc.file, s.saveAudio, s.pullAudio, err)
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
	s := sessionHTTP{store: f.s, clock: clock.Fixed{T: f.now}, pullAudio: true, audioList: testAudioList(t, f.now), saverKey: []byte(strings.Repeat("s", 32))}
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
	f.now = time.Date(2026, 12, 27, 0, 0, 0, 0, time.UTC)
	for _, id := range []string{"first", "second", "third"} {
		f.seed("owner", id, id, 1)
	}
	f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id='first'", f.now.AddDate(0, 0, -12))
	f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id='second'", f.now.AddDate(0, 0, -11))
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
	// It keeps the place of its publication, an hour ago.
	if len(sent) != 0 || f.slot() == nil || f.slot().After(f.now.Add(-59*time.Minute)) {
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

func TestAudioIsNotSettledIntoAListedConversation(t *testing.T) {
	s := newListedSaver(t)
	s.seed("owner", "bss_a", "merged-away", 1)
	s.exec("UPDATE sessions SET audio_retry_at=$1", s.now)
	replaceAudioFile(t, s.list.path, audioFile(s.now, audioEntry("r", "owner/survivor")))
	key := s.unsaved()[0]
	for into, want := range map[string]bool{"survivor": false, "another": true} {
		// Python asks with no pieces before it stores the first one.
		for _, pieces := range []string{`{}`, `{"saved":["` + key + `"]}`} {
			code, reply := s.call("owner", sessionAudioSavedPath, `{"session":"bss_a","into":"`+into+`","finished":false,"pieces":`+pieces+`}`)
			if code != http.StatusOK || reply.Saved != want {
				t.Fatalf("%s %s = %d %t", into, pieces, code, reply.Saved)
			}
		}
	}
	if code, _ := s.call("owner", sessionAudioSavedPath, `{"session":"bss_a","into":"a/b","pieces":{}}`); code != http.StatusUnprocessableEntity {
		t.Fatal(code)
	}
}

func TestOwedAudioLeavesOutTheListed(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 1)
	f.seed("other-owner", "bss_listed", "conv-listed", 1)
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1", f.now)
	f.exec("UPDATE sessions SET last_result_at=now()-interval '3 days' WHERE uid='other-owner'")
	s := sessionRuntime{store: f.s, audio: newAudioTasks(prometheus.NewRegistry(), nil), audioList: testAudioList(t, f.now)}
	for _, want := range []float64{1, 2} {
		if err := s.saveAudio(t.Context()); err != nil {
			t.Fatal(err)
		}
		checkGauge(t, s.audio.owed, want)
		s.audioList = nil
	}
}

func TestAudioClaimExpiringCopiesBeforeFresh(t *testing.T) {
	f := newSessionAudioFixture(t)
	now := time.Date(2026, 12, 27, 0, 0, 0, 0, time.UTC)
	for days := 3; days <= 14; days++ {
		id := "day" + strconv.Itoa(days)
		f.seed("owner", id, id, 2)
		written := now.AddDate(0, 0, days-14)
		f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2 WHERE session_id=$3", now.Add(-time.Duration(days)*time.Hour), now, id)
		f.exec("UPDATE session_chunks SET received_at=$1,object_generation=$2 WHERE session_id=$3", now, written.UnixMicro(), id)
		if days == 5 {
			f.exec("UPDATE session_chunks SET received_at=$1,object_generation=7 WHERE session_id=$2", written, id)
		}
	}
	for _, id := range []string{"leased", "handed", "settled"} {
		f.seed("owner", id, id, 1)
		f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id=$2", now.AddDate(0, 0, -13).UnixMicro(), id)
		f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id=$2", now.Add(time.Minute), id)
	}
	f.exec("UPDATE session_chunks SET audio_state='saved' WHERE session_id IN ('handed','settled')")
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='settled'", now.Add(-72*time.Hour))
	for first := 3; first <= 10; first += 2 {
		claims, err := f.s.ClaimAudio(t.Context(), now, 2, testAudioExclusions())
		if err != nil || len(claims) != 2 || claims[0].ID != "day"+strconv.Itoa(first) || claims[1].ID != "day"+strconv.Itoa(first+1) {
			t.Fatalf("first %d got %+v err %v", first, claims, err)
		}
	}
	claims, err := f.s.ClaimAudio(t.Context(), now.Add(time.Minute), 1, testAudioExclusions())
	if err != nil || len(claims) != 1 || claims[0].ID != "leased" {
		t.Fatal(claims, err)
	}
}

func TestAudioClaimHorizonCrossesAgeChange(t *testing.T) {
	f := newSessionAudioFixture(t)
	now := time.Date(2027, 1, 9, 0, 0, 0, 0, time.UTC)
	for _, id := range []string{"new", "old"} {
		f.seed("owner", id, id, 1)
		f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$1 WHERE session_id=$2", now, id)
		f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id=$2", now.UnixMicro(), id)
	}
	f.exec("UPDATE sessions SET last_result_at=$1 WHERE session_id='old'", now.AddDate(0, 0, -8))
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id='old'", now.AddDate(0, 0, -8).UnixMicro())
	claims, err := f.s.ClaimAudio(t.Context(), now, 1, testAudioExclusions())
	if err != nil || len(claims) != 1 || claims[0].ID != "old" {
		t.Fatal(claims, err)
	}
}

func TestAudioGrantConcurrentLastCredit(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.exec(`INSERT INTO session_audio_spend SELECT true,d,CASE WHEN d<DATE '2027-01-12' THEN 30000 ELSE 20000 END-5760-1
          FROM (SELECT (now() AT TIME ZONE 'UTC')::date AS d) today`)
	s := sessionHTTP{store: f.s, clock: clock.Fixed{T: f.now}, pullAudio: true, saverKey: []byte(strings.Repeat("s", 32))}
	mux := http.NewServeMux()
	s.mount(mux)
	replies := make(chan *httptest.ResponseRecorder, 6)
	for range 6 {
		go func() {
			replies <- audioRequest(mux, s.saverKey, "POST", sessionAudioClaimPath, ":"+strconv.FormatInt(f.now.Unix()+30, 10), `{"reserve":true}`)
		}()
	}
	granted := 0
	for range 6 {
		w := <-replies
		var reply struct {
			Seconds int `json:"grant_seconds"`
		}
		if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &reply) != nil {
			t.Fatal(w.Code, w.Body.String())
		}
		if reply.Seconds > 0 {
			granted++
		}
	}
	if granted != 1 {
		t.Fatal(granted)
	}
	f.exec("UPDATE session_audio_spend SET utc_day=utc_day+1,milli_usd=1")
	if seconds, err := f.s.ReserveAudio(t.Context()); err != nil || seconds != 0 {
		t.Fatal(seconds, err)
	}
	f.exec("UPDATE session_audio_spend SET utc_day=utc_day-2,milli_usd=30000")
	if seconds, err := f.s.ReserveAudio(t.Context()); err != nil || seconds <= 0 {
		t.Fatal(seconds, err)
	}
}
