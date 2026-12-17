package main

import (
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

	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionPaidReleaseRouteReleasesOnlyAfterThePlanIsPaid(t *testing.T) {
	ctx := t.Context()
	h := queuetest.Open(t, queuetest.Policy())
	pool, err := pgxpool.New(ctx, h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	store := sessionstore.New(pool, h.Store)
	if err := store.Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	if err := sessionprivacy.New(pool).Migrate(ctx); err != nil {
		t.Fatal(err)
	}
	now := time.Now()
	db := docstoretest.Open(t)
	const uid = "paid-release-owner"
	user := db.Raw.Collection("users").Doc(uid)
	if _, err := user.Set(ctx, map[string]any{}); err != nil {
		t.Fatal(err)
	}
	store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.Fixed{T: now}}
	for _, capture := range []float64{100, 200} {
		err := h.Store.Tenant(ctx, uid, func(sc *queue.Scope) error {
			_, _, err := store.Admit(ctx, sc.Admitting(), session.Chunk{UID: uid,
				Key:   session.Key(uid, capture, sha256.Sum256([]byte{byte(capture)})),
				State: session.Pending, Route: session.Soniox, CaptureStart: capture, CaptureEnd: capture + 8,
				Object: session.ObjectRef{URI: "gs://fixture/clip", Generation: 5}})
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	secret := []byte("synthetic-edge-key-at-least-32-bytes")
	states := map[string]int{}
	edge := sessionHTTP{queue: h.Store, store: store, secret: secret, clock: clock.Fixed{T: now},
		observeRelease: func(state string) { states[state]++ }}
	mux := http.NewServeMux()
	edge.mount(mux)
	call := func(owner, body string) (int, paidReleaseReply) {
		t.Helper()
		encoded := base64.RawURLEncoding.EncodeToString([]byte(owner)) + ":" + strconv.FormatInt(now.Unix()+30, 10)
		mac := hmac.New(sha256.New, secret)
		mac.Write([]byte(http.MethodPost + "\n" + sessionPaidRelease + "\n" + encoded))
		request := httptest.NewRequestWithContext(ctx, http.MethodPost, sessionPaidRelease, strings.NewReader(body))
		request.Header.Set("X-Omi-Session-Owner", encoded+"."+base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
		response := httptest.NewRecorder()
		mux.ServeHTTP(response, request)
		var reply paidReleaseReply
		if response.Code == http.StatusOK {
			if err := json.Unmarshal(response.Body.Bytes(), &reply); err != nil {
				t.Fatal(err)
			}
		}
		return response.Code, reply
	}
	reply := func(state string, chunks int64, seconds float64) paidReleaseReply {
		return paidReleaseReply{Version: 1, State: state, Chunks: chunks, Seconds: seconds}
	}
	const key = `{"key":"paid-release:checkout:cs_test"}`
	if code, got := call(uid, key); code != http.StatusOK || got != reply("unpaid", 0, 0) {
		t.Fatalf("free owner = %d %v", code, got)
	}
	if _, err := user.Set(ctx, map[string]any{"subscription": map[string]any{
		"plan": "unlimited_v2", "status": "active", "current_period_end": now.Add(7 * 24 * time.Hour).Unix(),
	}}); err != nil {
		t.Fatal(err)
	}
	if code, got := call(uid, key); code != http.StatusOK || got != reply("processing", 2, 16) {
		t.Fatalf("paid owner = %d %v", code, got)
	}
	if code, got := call(uid, key); code != http.StatusOK || got != reply("processing", 0, 0) {
		t.Fatalf("retried call = %d %v", code, got)
	}
	if states["unpaid"] != 1 || states["processing"] != 2 {
		t.Fatalf("observed = %v", states)
	}
	for _, body := range []string{`{}`, `{"key":""}`, `{"key":"` + strings.Repeat("k", 257) + `"}`, `{"key":"a","uid":"other"}`, `{"key":"a"}{}`} {
		if code, _ := call(uid, body); code != http.StatusUnprocessableEntity {
			t.Errorf("body %.40q = %d, want 422", body, code)
		}
	}
	request := httptest.NewRequestWithContext(ctx, http.MethodPost, sessionPaidRelease, strings.NewReader(key))
	response := httptest.NewRecorder()
	mux.ServeHTTP(response, request)
	if response.Code != http.StatusUnauthorized {
		t.Fatalf("missing owner proof = %d", response.Code)
	}
}

type paidReleaseReply struct {
	Version int     `json:"version"`
	State   string  `json:"state"`
	Chunks  int64   `json:"chunks"`
	Seconds float64 `json:"seconds"`
}
