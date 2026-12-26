package sessionstore

import (
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func audioStore(t *testing.T, now time.Time) (*Store, http.Handler) {
	t.Helper()
	s, _ := testStore(t)
	b := docstoretest.Open(t)
	for uid, fields := range map[string]map[string]any{
		"existing": {}, "new": {"new_free_transcription_grant": true},
		"paid": {"subscription": map[string]any{"plan": "plus", "current_period_end": now.Add(90 * 24 * time.Hour).Unix()}},
	} {
		if _, err := b.Raw.Doc("users/"+uid).Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
	s.Plans = &PlanReader{Docs: b.Store, Clock: clock.Fixed{T: now}}
	kit := apitest.Open(t, userstail.AudioUnit(s), apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	return s, kit.Handler()
}

func admitRecording(t *testing.T, s *Store, uid string, start, duration float64) {
	t.Helper()
	err := s.queue.Tenant(t.Context(), uid, func(sc *queue.Scope) error {
		key := session.Key(uid, start, sha256.Sum256([]byte("clip")))
		_, _, err := s.Admit(t.Context(), sc.Admitting(), session.Chunk{UID: uid, Key: key, CaptureStart: start, CaptureEnd: start + duration,
			State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/clip", Generation: 1},
			Metadata: json.RawMessage(`{"client_device_id":"` + iPhone + `"}`)})
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
}

func audioRequest(t *testing.T, h http.Handler, uid, key string, code int) userstail.Subscription {
	t.Helper()
	method, path := http.MethodGet, "/v1/users/me/subscription"
	if key != "" {
		method, path = http.MethodPost, "/v1/users/processing-backlog/process"
	}
	r := httptest.NewRequestWithContext(t.Context(), method, path, nil)
	r.Header.Set("Authorization", apitest.Bearer(uid))
	if key != "" {
		r.Header.Set("Idempotency-Key", key)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, r)
	if w.Code != code {
		t.Fatalf("%s %d: %s", path, w.Code, w.Body.String())
	}
	var v userstail.Subscription
	if key == "" {
		if err := json.Unmarshal(w.Body.Bytes(), &v); err != nil {
			t.Fatal(err)
		}
	} else if code == 200 {
		var reply userstail.Backlog
		if err := json.Unmarshal(w.Body.Bytes(), &reply); err != nil || reply.State != "processing" {
			t.Fatalf("choice: %s %v", w.Body, err)
		}
	}
	return v
}

// storeDecision records the edge's latest signed decision for the owner, as an
// admission under a claim does.
func storeDecision(t *testing.T, s *Store, uid string, seconds float64, at time.Time) {
	t.Helper()
	period := at.UTC().Format("2006-01")
	for _, q := range []string{`INSERT INTO owner_usage(uid) VALUES ($1) ON CONFLICT DO NOTHING`} {
		if _, err := s.pool.Exec(t.Context(), q, uid); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := s.pool.Exec(t.Context(), `INSERT INTO session_audio_reservations(uid,request_key,period,state,seconds)
 VALUES ($1,$2,$4,'none',$5),($1,$3,$4,'none',$6)`, uid, claimKey+period, claimAtKey+period, period, seconds, float64(at.Unix())); err != nil {
		t.Fatal(err)
	}
}

func TestLifecycleOnDemandAudio(t *testing.T) {
	now := time.Date(2026, 12, 31, 23, 59, 59, 0, time.UTC)
	s, h := audioStore(t, now)
	for i := 1; i <= 22; i++ {
		admitRecording(t, s, "existing", float64(i*1000), 2)
	}
	admitRecording(t, s, "existing", 22004, 3)
	// No decision yet: the monthly limit is known and what is left of it is not. A zero
	// limit would tell a free owner there is no monthly cap.
	if v := audioRequest(t, h, "existing", "", 200); v.SecondsLimit != 18000 || v.Allowance.Remaining != nil || v.Allowance.Mode != "managed" {
		t.Fatalf("no decision: limit = %d allowance = %+v", v.SecondsLimit, v.Allowance)
	}
	// Python's allowance decision for the month: the whole 18000 seconds are left.
	storeDecision(t, s, "existing", 18000, now)
	v := audioRequest(t, h, "existing", "", 200)
	held := v.Held
	if held == nil || held.Count != 22 || held.Seconds != 47 || len(held.Recordings) != 20 || held.Recordings[0].StartedAt != 22000 || held.Recordings[0].Seconds != 5 || held.Recordings[19].StartedAt != 3000 || held.ResetAt != now.Unix()+1 || v.SecondsLimit != 18000 {
		t.Fatalf("held = %+v limit = %d", held, v.SecondsLimit)
	}
	if got := audioRequest(t, h, "paid", "", 200); got.Held != nil {
		t.Fatal("tenant leak")
	}
	s.Plans.Clock = clock.Fixed{T: now.Add(time.Minute)}
	storeDecision(t, s, "existing", 18000, now.Add(time.Minute)) // the edge speaks again in the new month
	audioRequest(t, h, "existing", "short", 422)
	if got, err := s.Claim(t.Context(), session.GPU, 1, 5, time.Minute); err != nil || len(got) != 0 {
		t.Fatalf("implicit release: %v %v", got, err)
	}
	audioRequest(t, h, "existing", "request-one", 200)
	if got := audioRequest(t, h, "existing", "", 200); got.Held != nil || got.SecondsUsed != 47 {
		t.Fatalf("after choice: %+v", got)
	}
	admitRecording(t, s, "existing", 24000, 1)
	audioRequest(t, h, "existing", "request-one", 200)
	if got := audioRequest(t, h, "existing", "", 200); got.Held == nil || got.Held.Seconds != 1 {
		t.Fatalf("replay applied to new upload: %+v", got)
	}
	if got, err := s.Claim(t.Context(), session.GPU, 1, 5, time.Minute); err != nil || len(got) != 1 {
		t.Fatalf("released: %v %v", got, err)
	}
}

func TestLifecycleIntroductoryAllowance(t *testing.T) {
	now := time.Date(2026, 12, 15, 0, 0, 0, 0, time.UTC)
	s, h := audioStore(t, now)
	for i := 1; i <= 4; i++ {
		admitRecording(t, s, "new", float64(i*10000), 6000)
	}
	v := audioRequest(t, h, "new", "", 200)
	if v.SecondsUsed != 18000 || v.Held == nil || v.Held.Seconds != 6000 || v.Allowance.Mode != "on_device" || v.Backlog.State != "capped" {
		t.Fatalf("intro cap = %+v", v)
	}
	audioRequest(t, h, "new", "no-budget", 402)
	// Conversation erasure cannot re-open the introductory balance.
	if tag, err := s.pool.Exec(t.Context(), `DELETE FROM sessions WHERE uid='new' AND capture_start_s=10000`); err != nil || tag.RowsAffected() != 1 {
		t.Fatalf("erase session: %v %v", tag, err)
	}
	if got := audioRequest(t, h, "new", "", 200); got.SecondsUsed != 18000 {
		t.Fatalf("erasure restored budget: %+v", got)
	}
	s.Plans.Clock = clock.Fixed{T: now.AddDate(0, 1, 0)}
	admitRecording(t, s, "new", 50000, 6000)
	if got := audioRequest(t, h, "new", "", 200); got.Held == nil || got.Held.Seconds != 12000 || got.SecondsUsed != 0 {
		t.Fatalf("repeat intro: %+v", got)
	}
	audioRequest(t, h, "new", "no-budget", 402)
	audioRequest(t, h, "new", "manual-choice", 200)
	if got := audioRequest(t, h, "new", "", 200); got.Held != nil || got.SecondsUsed != 12000 {
		t.Fatalf("manual release: %+v", got)
	}
}

func TestLifecycleCustodyOwners(t *testing.T) {
	now := time.Unix(1800000000, 0)
	s, _ := audioStore(t, now)
	for _, uid := range []string{"existing", "paid", "new"} {
		admitRecording(t, s, uid, 100, 1)
		admitRecording(t, s, uid, 103, 1)
	}
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET received_at=$1::timestamptz-
 CASE WHEN uid='new' THEN interval '2 hours' ELSE interval '25 hours' END`, now); err != nil {
		t.Fatal(err)
	}
	if got, err := s.CustodyCounts(t.Context(), now); err != nil || got != (Custody{PaidOverDay: 1, WithoutConversation: 2}) {
		t.Fatalf("custody = %+v %v", got, err)
	}
	// Failed chunks still have retained audio. A pending-only scan loses these owners.
	if _, err := s.pool.Exec(t.Context(), `UPDATE session_chunks SET state='failed' WHERE uid='existing'`); err != nil {
		t.Fatal(err)
	}
	if _, err := s.pool.Exec(t.Context(), `UPDATE sessions SET conversation_id='linked' WHERE uid='paid'`); err != nil {
		t.Fatal(err)
	}
	if got, err := s.CustodyCounts(t.Context(), now); err != nil || got != (Custody{PaidOverDay: 1, WithoutConversation: 1}) {
		t.Fatalf("linked = %+v %v", got, err)
	}
}
