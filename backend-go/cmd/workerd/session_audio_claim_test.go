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
	t.Parallel()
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
	t.Parallel()
	for _, tc := range []struct {
		mode, key         string
		valid, send, pull bool
	}{
		{"", "", true, true, false}, {"off", "", true, false, false}, {"pull", "", false, false, false},
		{"pull", preflightEdgeKey, false, false, false}, {"pull", "short", false, false, false},
		{"pull", strings.Repeat("x", 32), true, false, true}, {"on", strings.Repeat("x", 32), true, true, false},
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

// Two pods each get one recent publication even while the oldest recent
// row is locked. Neither may take the other's work or an active lease.
func TestAudioClaimsDisjoint(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.now = time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	for i, id := range []string{"later", "gone", "first", "second", "third", "locked", "new1", "new2"} {
		f.seed("owner", id, id, 1)
		published := f.now.Add(-48 * time.Hour)
		if i >= 5 {
			published = f.now
		}
		f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2 WHERE session_id=$3", f.now, published, id)
		f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id=$2", f.now.Add(time.Duration(i-9)*8*time.Hour), id)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='later'", f.now.Add(time.Minute))
	f.exec("UPDATE sessions SET deleted_at=$1 WHERE session_id='gone'", f.now)
	lockAudioSession(t, f, "locked")
	s := sessionHTTP{store: f.s, clock: clock.Fixed{T: f.now}, pullAudio: true, saverKey: []byte(strings.Repeat("s", 32))}
	mux := http.NewServeMux()
	s.mount(mux)
	responses := make(chan *httptest.ResponseRecorder, 2)
	for range 2 {
		go func() {
			responses <- audioRequest(mux, s.saverKey, "POST", sessionAudioClaimPath, ":"+strconv.FormatInt(f.now.Unix()+30, 10), `{"limit":2}`)
		}()
	}
	remaining := map[string]bool{"first": true, "second": true, "new1": true, "new2": true}
	for range 2 {
		w := <-responses
		var reply struct {
			Version  int `json:"version"`
			Sessions []struct {
				UID     string `json:"uid"`
				Session string `json:"session"`
			} `json:"sessions"`
		}
		if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &reply) != nil || reply.Version != 1 || len(reply.Sessions) != 2 || strings.Contains(w.Body.String(), `"more"`) {
			t.Fatal(w.Code, w.Body.String())
		}
		for i, claim := range reply.Sessions {
			if claim.UID != "owner" || !remaining[claim.Session] || strings.HasPrefix(claim.Session, "new") != (i == 1) {
				t.Errorf("unexpected claim %s", w.Body.String())
			}
			delete(remaining, claim.Session)
		}
	}
	var n int
	if err := f.pool.QueryRow(t.Context(), "SELECT count(*) FROM sessions WHERE audio_retry_at=$1", f.now.Add(15*time.Minute)).Scan(&n); err != nil || n != 4 {
		t.Fatal(n, err)
	}
}

func lockAudioSession(t *testing.T, f sessionAudioFixture, id string) {
	t.Helper()
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if rollbackErr := tx.Rollback(context.Background()); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	})
	if _, err = tx.Exec(t.Context(), "SELECT FROM sessions WHERE session_id=$1 FOR UPDATE", id); err != nil {
		t.Fatal(err)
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
	lockAudioSession(t, f, "first")
	ctx, cancel := context.WithTimeout(t.Context(), 2*time.Second)
	defer cancel()
	claims, _, err := f.s.ClaimAudio(ctx, f.now, 1)
	if err != nil || len(claims) != 1 || claims[0].ID != "second" {
		t.Fatal(claims, err)
	}
}

// The oldest mark can be a fresh copy. A retry can be the oldest copy.
func TestAudioClaimSharesABatchBetweenNewAndOldest(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	for i := range 10 {
		id := "old" + strconv.Itoa(i)
		f.seed("owner", id, id, 1)
		written := now.Add(time.Duration(i-80) * time.Hour)
		f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2 WHERE session_id=$3", now.Add(-time.Duration(i)*time.Hour), written, id)
		f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id=$2", written, id)
	}
	for i := range 2 {
		id := "new" + strconv.Itoa(i)
		f.seed("owner", id, id, 1)
		f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2 WHERE session_id=$3", now.Add(-48*time.Hour), now.Add(-24*time.Hour), id)
		f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id=$2", now.Add(time.Duration(i-18)*time.Hour).UnixMicro(), id)
	}
	wantAudioClaim(t, f, now, 1, "old0")
	wantAudioClaim(t, f, now, 8, "old1 old2 old3 old4 old5 old6 old7 new0")
	wantAudioClaim(t, f, now, 8, "old8 old9 new1")
	wantAudioClaim(t, f, now, 8, "")
}

func wantAudioClaim(t *testing.T, f sessionAudioFixture, now time.Time, limit int, want string) {
	t.Helper()
	claims, _, err := f.s.ClaimAudio(t.Context(), now, limit)
	if err != nil {
		t.Fatal(err)
	}
	var ids []string
	for _, claim := range claims {
		ids = append(ids, claim.ID)
	}
	if got := strings.Join(ids, " "); got != want {
		t.Fatalf("claimed %q, want %q", got, want)
	}
}

// The saver may not list the raw audio of a live or merged recording, so it hands the finished pieces back.
func TestAudioPullAsksPythonOnlyForWhatIsHandedBack(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.seed("owner", "bss_a", "conv-a", 2)
	var sent []sessionstore.AudioTarget
	f.s.AudioPull = true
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

func TestAudioClaimExpiringCopiesBeforeFresh(t *testing.T) {
	t.Parallel()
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
		claims, _, err := f.s.ClaimAudio(t.Context(), now, 2)
		if err != nil || len(claims) != 2 || claims[0].ID != "day"+strconv.Itoa(first) || claims[1].ID != "day"+strconv.Itoa(first+1) {
			t.Fatalf("first %d got %+v err %v", first, claims, err)
		}
	}
	claims, _, err := f.s.ClaimAudio(t.Context(), now.Add(time.Minute), 1)
	if err != nil || len(claims) != 1 || claims[0].ID != "leased" {
		t.Fatal(claims, err)
	}
}

// Just one copy inside the window removes the preference for the whole
// batch, even if the remaining copies are much younger.
func TestAudioClaimHorizonCrossesAgeChange(t *testing.T) {
	t.Parallel()
	switchAt := time.Date(2027, 1, 11, 18, 0, 0, 0, time.UTC)
	before := switchAt.Add(-10*24*time.Hour - time.Microsecond)
	for _, tc := range []struct {
		name string
		now  time.Time
		age  time.Duration
		want string
	}{
		{"outside", before, 96*time.Hour - time.Microsecond, "first recent"},
		{"exactly ten days", before, 96 * time.Hour, "first second"},
		{"cutover at horizon", before.Add(time.Microsecond), 72 * time.Hour, "first second"},
		{"seven day retention", switchAt, 72 * time.Hour, "first second"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newSessionAudioFixture(t)
			for i, id := range []string{"first", "second", "recent"} {
				f.seed("owner", id, id, 1)
				published := tc.now.Add(-48 * time.Hour)
				if id == "recent" {
					published = tc.now
				}
				f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2 WHERE session_id=$3", tc.now, published, id)
				written := tc.now.Add(-tc.age + time.Duration(i)*24*time.Hour)
				f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id=$2", written.UnixMicro(), id)
			}
			wantAudioClaim(t, f, tc.now, 2, tc.want)
		})
	}
}

func TestAudioGrantConcurrentLastCredit(t *testing.T) {
	t.Parallel()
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

// A new process sees an old mark immediately. An existing one must come
// back for it even when every intervening claim finds younger work.
func TestAudioClaimRevisitsOldMarks(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	for i, id := range []string{"a", "b", "c", "d", "e"} {
		f.seed("owner", id, id, 1)
		f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id=$2", now.Add(time.Duration(i-200)*time.Hour), id)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id>='c'", now)
	wantAudioClaim(t, f, now, 1, "c")
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id<'c'", now)
	wantAudioClaim(t, f, now.Add(time.Minute), 1, "d")
	restarted := f
	restarted.s = sessionstore.New(f.pool, f.q)
	wantAudioClaim(t, restarted, now.Add(time.Minute), 1, "a")
	wantAudioClaim(t, f, now.Add(10*time.Minute), 1, "e")
	wantAudioClaim(t, f, now.Add(15*time.Minute), 2, "c")
	wantAudioClaim(t, f, now.Add(time.Hour), 2, "a b")
}

// Settlement stopped deleting copies on December 23, 2026 at 04:29 UTC. Some copies settled before that
// still exist, and the row cannot tell which, so write order alone decides.
func TestAudioClaimOrdersOldSettlementsByWriteTime(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	cutoff := time.Date(2026, 12, 23, 4, 29, 0, 0, time.UTC)
	for id, written := range map[string]time.Time{
		"gone": cutoff.Add(-2 * time.Hour), "late": cutoff.Add(-time.Hour), "edge": cutoff,
		"first": now.Add(-72 * time.Hour), "second": now.Add(-48 * time.Hour),
	} {
		f.seed("owner", id, id, 1)
		f.exec("UPDATE session_chunks SET received_at=$1,settled_at=$1 WHERE session_id=$2", written, id)
	}
	f.exec("UPDATE session_chunks SET settled_at=$1 WHERE session_id='late'", cutoff)
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2", now, now.Add(-48*time.Hour))
	f.exec("UPDATE sessions SET last_result_at=$1 WHERE session_id='gone'", now)
	wantAudioClaim(t, f, now, 2, "gone late")
	wantAudioClaim(t, f, now, 2, "edge first")
	wantAudioClaim(t, f, now, 2, "second")
	wantAudioClaim(t, f, now, 2, "")
	// The bucket's own age rule moves the floor on.
	f.exec("UPDATE sessions SET audio_retry_at=$1", now)
	wantAudioClaim(t, f, now.Add(19*24*time.Hour), 1, "second")
}

// The earliest retry time need not belong to the oldest leased copy.
// An unlocked session must not be skipped when that retry comes due.
func TestAudioClaimRewindsBeforeRetryAndUnlock(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	for i, id := range []string{"later", "earlier", "locked", "a", "b", "c"} {
		f.seed("owner", id, id, 1)
		f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id=$2", now.Add(time.Duration(i-200)*time.Hour), id)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1", now)
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='later'", now.Add(2*time.Minute))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='earlier'", now.Add(time.Minute))
	tx, err := f.pool.Begin(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	if _, err = tx.Exec(t.Context(), "SELECT FROM sessions WHERE session_id='locked' FOR UPDATE"); err != nil {
		t.Fatal(err)
	}
	got, _, err := f.s.ClaimAudio(t.Context(), now, 1)
	if rollbackErr := tx.Rollback(t.Context()); rollbackErr != nil {
		t.Fatal(rollbackErr)
	}
	if err != nil || len(got) != 1 || got[0].ID != "a" {
		t.Fatal(got, err)
	}
	wantAudioClaim(t, f, now.Add(time.Second), 1, "locked")
	wantAudioClaim(t, f, now.Add(time.Minute), 1, "earlier")
	wantAudioClaim(t, f, now.Add(2*time.Minute), 2, "later b")
}

func TestAudioClaimUsesPublishedCopiesOnly(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	f.seed("owner", "middle", "middle", 1)
	f.seed("owner", "mixed", "mixed", 4)
	f.exec("UPDATE sessions SET audio_retry_at=$1", now)
	f.exec("UPDATE session_chunks SET received_at=$1", now.Add(-200*time.Hour))
	f.exec(`UPDATE session_chunks SET received_at=received_at+interval '1 hour' WHERE session_id='middle'`)
	f.exec(`UPDATE session_chunks SET result_revision=4 WHERE session_id='mixed' AND capture_start_s=102`)
	f.exec(`UPDATE session_chunks SET staging_purge_at=$1 WHERE session_id='mixed' AND capture_start_s=104`, now)
	f.exec(`UPDATE session_chunks SET metadata='{"phone_retry_blocked":true}' WHERE session_id='mixed' AND capture_start_s=106`)
	f.exec(`UPDATE session_chunks SET received_at=received_at+interval '2 hours' WHERE session_id='mixed' AND capture_start_s=108`)
	wantAudioClaim(t, f, now, 2, "middle mixed")
}

func TestAudioClaimSkipsOwnersUntilStorageIsBackOn(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	now := time.Date(2026, 12, 28, 0, 0, 0, 0, time.UTC)
	for i, id := range []string{"refused", "deleting", "purging", "first", "second", "listing"} {
		f.seed(id, id, id, 1)
		f.exec("UPDATE session_chunks SET received_at=$1 WHERE session_id=$2", now.Add(time.Duration(i-80)*time.Hour), id)
	}
	f.exec("UPDATE sessions SET audio_retry_at=$1,last_result_at=$2", now, now.Add(-48*time.Hour))
	f.exec("UPDATE sessions SET last_result_at=$1 WHERE uid='refused'", now)
	f.exec("UPDATE session_chunks SET audio_state='saved' WHERE uid='listing'")
	f.exec(`INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting,purge_staging)
		VALUES ('refused',now(),1,'',true,false,false), ('deleting',now(),1,'',true,true,false),
		('purging',now(),1,'',false,false,true), ('listing',now(),1,'',true,false,false)`)
	wantAudioClaim(t, f, now, 2, "first second")
	wantAudioClaim(t, f, now, 8, "")
	var unchanged int
	if err := f.pool.QueryRow(t.Context(), "SELECT count(*) FROM sessions WHERE audio_retry_at=$1", now).Scan(&unchanged); err != nil || unchanged != 4 {
		t.Fatal(unchanged, err)
	}
	f.exec("UPDATE session_owner_privacy SET refused=false WHERE uid='refused'")
	wantAudioClaim(t, f, now.Add(time.Second), 1, "")
	wantAudioClaim(t, f, now.Add(time.Hour), 1, "refused")
}
