package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

var grantSecret = []byte("synthetic-edge-key-at-least-32-bytes")

func signAllowance(subject, claim string) string {
	mac := hmac.New(sha256.New, grantSecret)
	mac.Write([]byte("allowance\n" + http.MethodPost + "\n" + sessionAdmissionPath + "\n" + subject + "\n" + claim))
	return claim + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func signOwner(method, path, subject string) string {
	mac := hmac.New(sha256.New, grantSecret)
	mac.Write([]byte(method + "\n" + path + "\n" + subject))
	return subject + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func TestSessionAllowanceIsSignedToTheRequestOwnerAndProof(t *testing.T) {
	t.Parallel()
	now := time.Unix(100, 0)
	s := sessionHTTP{secret: grantSecret, clock: clock.Fixed{T: now}, byok: true}
	owner := base64.RawURLEncoding.EncodeToString([]byte("owner"))
	subject := owner + ":125:platform"
	build := func(path, subject, grant string) *http.Request {
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, path, nil)
		r.Header.Set("X-Omi-Session-Owner", signOwner(http.MethodPost, path, subject))
		if grant != "" {
			r.Header.Set(sessionAllowanceHeader, grant)
		}
		return r
	}
	good := signAllowance(subject, "600:2026-12")
	for name, tc := range map[string]struct {
		request *http.Request
		want    *session.AllowanceClaim
	}{
		"funded":         {build(sessionAdmissionPath, subject, signAllowance(subject, "funded:2026-12")), &session.AllowanceClaim{Funded: true, Period: "2026-12"}},
		"recording":      {build(sessionAdmissionPath, subject, signAllowance(subject, "recording:2026-12")), &session.AllowanceClaim{Funded: true, Period: "2026-12"}},
		"signed":         {build(sessionAdmissionPath, subject, good), &session.AllowanceClaim{Seconds: 600, Period: "2026-12"}},
		"absent":         {build(sessionAdmissionPath, subject, ""), nil},
		"other seconds":  {build(sessionAdmissionPath, subject, "6000:2026-12"+good[len("600:2026-12"):]), nil},
		"other period":   {build(sessionAdmissionPath, subject, "600:2026-11"+good[len("600:2026-12"):]), nil},
		"other proof":    {build(sessionAdmissionPath, owner+":126:platform", good), nil},
		"other owner":    {build(sessionAdmissionPath, base64.RawURLEncoding.EncodeToString([]byte("other"))+":125:platform", good), nil},
		"no signature":   {build(sessionAdmissionPath, subject, "600:2026-12"), nil},
		"zero seconds":   {build(sessionAdmissionPath, subject, signAllowance(subject, "0:2026-12")), &session.AllowanceClaim{Period: "2026-12"}},
		"negative":       {build(sessionAdmissionPath, subject, signAllowance(subject, "-1:2026-12")), nil},
		"not a number":   {build(sessionAdmissionPath, subject, signAllowance(subject, "x:2026-12")), nil},
		"long period":    {build(sessionAdmissionPath, subject, signAllowance(subject, "600:2026-123")), nil},
		"another route":  {build(sessionPaidRelease, subject, good), nil},
		"byok":           {build(sessionAdmissionPath, owner+":125:byok", signAllowance(owner+":125:byok", "600:2026-12")), nil},
		"garbage header": {build(sessionAdmissionPath, subject, "....."), nil},
	} {
		got := s.owner(tc.request)
		if name == "another route" || name == "byok" {
			// A grant belongs to a platform-funded admission only.
			if got.allowance != nil {
				t.Errorf("%s: grant accepted: %+v", name, got.allowance)
			}
			continue
		}
		if got.uid == "" && tc.want != nil {
			t.Errorf("%s: owner proof refused", name)
		}
		switch {
		case tc.want == nil && got.allowance != nil, tc.want != nil && (got.allowance == nil || *got.allowance != *tc.want):
			t.Errorf("%s: grant = %+v, want %+v", name, got.allowance, tc.want)
		}
	}
}

func TestSessionAdmissionObeysTheSignedAllowance(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	now := time.Now().UTC()
	db := docstoretest.Open(t)
	for _, uid := range []string{"free-a", "free-b", "free-c", "free-d", "free-e"} {
		if _, err := db.Raw.Collection("users").Doc(uid).Set(ctx, map[string]any{}); err != nil {
			t.Fatal(err)
		}
	}
	store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.Fixed{T: now}}
	edge := sessionHTTP{queue: q, store: store, secret: grantSecret, clock: clock.Fixed{T: now},
		intake: session.Intake{Queue: q, Store: store, Objects: &memoryObjects{}}, admitUpload: privacy.AdmitPrepared}
	mux := http.NewServeMux()
	edge.mount(mux)
	period := now.Format("2006-01")
	post := func(uid string, capture float64, grant string) {
		t.Helper()
		raw, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "fresh",
			Chunks: []sessionAudioWire{{Bytes: speechSessionWAV(60), Capture: capture, Route: session.GPU,
				Meta: session.Metadata{EngineEpoch: 1}}}})
		if err != nil {
			t.Fatal(err)
		}
		subject := base64.RawURLEncoding.EncodeToString([]byte(uid)) + ":" + strconv.FormatInt(now.Unix()+30, 10) + ":platform"
		request := httptest.NewRequestWithContext(ctx, http.MethodPost, sessionAdmissionPath, bytes.NewReader(raw))
		request.Header.Set("X-Omi-Session-Owner", signOwner(http.MethodPost, sessionAdmissionPath, subject))
		if grant != "" {
			request.Header.Set(sessionAllowanceHeader, signAllowance(subject, grant))
		}
		response := httptest.NewRecorder()
		mux.ServeHTTP(response, request)
		if response.Code != http.StatusOK {
			t.Fatalf("admission = %d %s", response.Code, response.Body)
		}
	}
	claimable := func(uid string) float64 {
		t.Helper()
		var seconds float64
		if err := pool.QueryRow(ctx, `SELECT COALESCE(sum(capture_end_s-capture_start_s),0) FROM session_chunks
 WHERE uid=$1 AND ready_at<>'infinity'`, uid).Scan(&seconds); err != nil {
			t.Fatal(err)
		}
		return seconds
	}
	// 90 seconds left: the second minute crosses the limit and runs with its upload; the third finds nothing left.
	post("free-a", 1000, "90:"+period)
	post("free-a", 2000, "90:"+period)
	post("free-a", 3000, "90:"+period)
	if got := claimable("free-a"); got != 120 {
		t.Fatalf("granted owner claimable = %v, want 120", got)
	}
	// A funded decision admits an owner Go reads as plain Basic (a promo, say), unmetered.
	post("free-d", 1000, "funded:"+period)
	post("free-d", 2000, "funded:"+period)
	if got := claimable("free-d"); got != 120 {
		t.Fatalf("funded owner claimable = %v, want 120", got)
	}
	// No claim, an old edge, or another month: held, as before.
	post("free-b", 1000, "")
	post("free-c", 1000, "90:2020-01")
	post("free-e", 1000, "0:"+period) // a signed zero holds
	for _, uid := range []string{"free-b", "free-c", "free-e"} {
		if got := claimable(uid); got != 0 {
			t.Fatalf("%s claimable = %v, want 0", uid, got)
		}
	}
}

func TestWaitingIsReportedToItsOwnerOnly(t *testing.T) {
	t.Parallel()
	store, _, pool, q := openSessionHTTPTestStores(t)
	now := time.Now().UTC()
	edge := sessionHTTP{queue: q, store: store, secret: grantSecret, clock: clock.Fixed{T: now}}
	mux := http.NewServeMux()
	edge.mount(mux)
	for _, statement := range []string{
		`INSERT INTO queue_tenants(uid) VALUES ('owner'),('neighbour')`,
		`INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s) VALUES ('owner','s','c',0,90)`,
		`INSERT INTO session_chunks(uid,chunk_key,session_id,capture_start_s,capture_end_s,state,received_at,kind)
 VALUES ('owner','a','s',0,90,'pending','2026-12-05','external_upload')`,
	} {
		if _, err := pool.Exec(t.Context(), statement); err != nil {
			t.Fatal(err)
		}
	}
	proof := func(uid, path string, expires time.Duration) string {
		subject := base64.RawURLEncoding.EncodeToString([]byte(uid)) + ":" + strconv.FormatInt(now.Add(expires).Unix(), 10)
		return signOwner(http.MethodGet, path, subject)
	}
	ask := func(signed string) *httptest.ResponseRecorder {
		request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, sessionWaitingPath, nil)
		request.Header.Set("X-Omi-Session-Owner", signed)
		response := httptest.NewRecorder()
		mux.ServeHTTP(response, request)
		return response
	}
	for uid, want := range map[string]string{"owner": `{"2026-12":90}`, "neighbour": `{}`} {
		var reply struct {
			Version int             `json:"version"`
			Waiting json.RawMessage `json:"waiting"`
		}
		response := ask(proof(uid, sessionWaitingPath, 30*time.Second))
		if err := json.Unmarshal(response.Body.Bytes(), &reply); err != nil || response.Code != http.StatusOK || reply.Version != 1 || string(reply.Waiting) != want {
			t.Fatalf("%s: %d %s: %v", uid, response.Code, response.Body, err)
		}
	}
	for name, signed := range map[string]string{
		"none": "", "for another route": proof("owner", sessionUsagePath, 30*time.Second), "expired": proof("owner", sessionWaitingPath, -time.Second),
	} {
		if response := ask(signed); response.Code == http.StatusOK {
			t.Fatalf("proof %s was accepted: %s", name, response.Body)
		}
	}
}

func TestRepeatChecksDefaultOn(t *testing.T) {
	t.Parallel()
	env := fixtureEnv()
	var cfg sessionConfig
	if err := cfg.read(envLookup(env)); err != nil || cfg.disableRepeatCheck {
		t.Fatalf("default: %v, %v", cfg.disableRepeatCheck, err)
	}
	env["GO_BATCH_REPEAT_CHECK_ENABLED"] = "off"
	if err := cfg.read(envLookup(env)); err != nil || !cfg.disableRepeatCheck {
		t.Fatalf("disabled: %v, %v", cfg.disableRepeatCheck, err)
	}
	env["GO_BATCH_REPEAT_CHECK_ENABLED"] = "false"
	if err := cfg.read(envLookup(env)); err == nil {
		t.Fatal("a value that is neither on nor off was accepted")
	}
}

func (f *resendFixture) publishPendingSpeech() {
	f.t.Helper()
	// The replay leaves the completed file pending exactly once. With no
	// recording lookup available, the next day's publish must keep its reservation.
	if f.one("SELECT count(*) FROM session_chunks WHERE metadata ? 'speech_due'") != 1 || f.reserved() != 4 {
		f.t.Fatal("completed resend did not keep its pending charge")
	}
	f.exec("UPDATE session_chunks SET settled_at=now()-interval '24 hours'")
	if _, _, _, err := f.gpu.store.OwnerSpeech(f.t.Context(), "owner"); err != nil {
		f.t.Fatal(err)
	}
}
