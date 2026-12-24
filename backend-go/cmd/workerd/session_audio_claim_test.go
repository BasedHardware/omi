package main

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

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
	s := sessionHTTP{secret: []byte(strings.Repeat("e", 32)), saverKey: []byte(strings.Repeat("s", 32)), clock: clock.Fixed{T: time.Unix(100, 0)}}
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
	w := audioRequest(routes, s.saverKey, "POST", sessionAudioClaimPath, ":130", `{"limit":64}`)
	if w.Code != 200 || !strings.Contains(w.Body.String(), `"sessions":[]`) {
		t.Fatal("disabled", w.Code, w.Body.String())
	}
}

func TestAudioSaverConfig(t *testing.T) {
	for _, tc := range []struct {
		mode, key         string
		valid, send, pull bool
	}{
		{"", "", true, true, false}, {"off", "", true, false, false}, {"pull", "", false, false, false},
		{"pull", preflightEdgeKey, false, false, false}, {"pull", "short", false, false, false},
		{"pull", strings.Repeat("x", 32), true, true, true}, {"on", strings.Repeat("x", 32), true, true, false},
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
	s := sessionHTTP{store: f.s, clock: clock.Fixed{T: f.now}, pullAudio: true, saverKey: []byte(strings.Repeat("s", 32))}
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
	claims, err := f.s.ClaimAudio(ctx, f.now, 1)
	if err != nil || len(claims) != 1 || claims[0].ID != "second" {
		t.Fatal(claims, err)
	}
}

// Live recordings hold audio the saver may not list, so only Python is asked for them.
func TestAudioPullLeavesLiveRecordingsToPython(t *testing.T) {
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "bss_a", 2)
	f.seed("owner", "bss_live", "conv-live", 1)
	f.exec("UPDATE sessions SET live=true WHERE session_id='bss_live'")
	var sent []sessionstore.AudioTarget
	f.s.AudioPull = true
	f.s.Audio = audioOffer(func(_ queue.Admitting, target sessionstore.AudioTarget) { sent = append(sent, target) })
	f.publish("bss_a", 4)
	f.publish("bss_live", 4)
	if len(sent) != 1 || sent[0].ID != "bss_live" {
		t.Fatalf("asked Python for %+v, want only the live recording", sent)
	}
	later := f.now.Add(time.Hour)
	claims, err := f.s.ClaimAudio(t.Context(), later, 64)
	if err != nil || len(claims) != 1 || claims[0].ID != "bss_a" {
		t.Fatalf("the saver claimed %+v, %v", claims, err)
	}
	overdue, err := f.s.OverdueAudio(t.Context(), later.Add(time.Hour))
	if err != nil || len(overdue) != 1 || overdue[0].ID != "bss_live" {
		t.Fatalf("overdue = %+v, %v", overdue, err)
	}
	// A partial save leaves the rest to the next claim, not to Python.
	f.settle("saved", true, f.unsaved()[0])
	if len(sent) != 1 || f.slot() == nil || f.slot().After(f.now) {
		t.Fatalf("sent = %+v, slot = %v", sent, f.slot())
	}
	body := `{"session":"bss_a","pieces":{},"finished":false,"hand_back":true}`
	if code, reply := f.call("owner", sessionAudioSavedPath, body); code != http.StatusOK || !reply.Saved {
		t.Fatalf("hand back = %d %+v", code, reply)
	}
	if len(sent) != 2 || sent[1].ID != "bss_a" || sent[1].Revision != 4 || sent[1].Retry.IsZero() || !f.slot().After(f.now) {
		t.Fatalf("handed back = %+v, slot = %v", sent, f.slot())
	}
	// Finished meanwhile: nothing is asked for again.
	f.exec("UPDATE sessions SET audio_retry_at=NULL")
	if code, reply := f.call("owner", sessionAudioSavedPath, body); code != http.StatusOK || reply.Saved || len(sent) != 2 {
		t.Fatalf("finished session: %d %+v, sent = %d", code, reply, len(sent))
	}
}
