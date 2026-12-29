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
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionPaidReleaseRejectsOlderBeforeReadingThePlan(t *testing.T) {
	for _, body := range []string{
		`{"key":"paid","older":true}`, `{"key":"paid","older":true,"dry_run":true}`,
		`{"key":"paid","older":false}`, `{"key":"paid","OLDer":null}`,
		`{"key":"paid","older":true,"Older":false}`, `{"key":"paid","older":true,"older":null}`,
	} {
		request := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPaidRelease, strings.NewReader(body))
		response := httptest.NewRecorder()
		sessionHTTP{}.paidRelease(response, request, sessionOwnerProof{uid: "owner"})
		if response.Code != http.StatusUnprocessableEntity || !strings.Contains(response.Body.String(), "older audio releases are disabled") {
			t.Fatalf("%s = %d %s", body, response.Code, response.Body)
		}
	}
}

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
	const uid, deleting, erased = "paid-release-owner", "paid-release-deleting", "paid-release-erased"
	paidPlan := map[string]any{"subscription": map[string]any{
		"plan": "unlimited_v2", "status": "active", "current_period_end": now.Add(7 * 24 * time.Hour).Unix(),
	}}
	user := db.Raw.Collection("users").Doc(uid)
	for owner, fields := range map[string]map[string]any{uid: {}, deleting: {}, erased: paidPlan} {
		if _, err := db.Raw.Collection("users").Doc(owner).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.Fixed{T: now}}
	admit := func(owner string, capture float64) {
		t.Helper()
		err := h.Store.Tenant(ctx, owner, func(sc *queue.Scope) error {
			_, _, err := store.Admit(ctx, sc.Admitting(), session.Chunk{UID: owner,
				Key:   session.Key(owner, capture, sha256.Sum256([]byte{byte(capture)})),
				State: session.Pending, Route: session.Soniox, CaptureStart: capture, CaptureEnd: capture + 8,
				Object: session.ObjectRef{URI: "gs://fixture/clip", Generation: 5}})
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
	}
	admit(uid, 100)
	admit(uid, 200)
	admit(deleting, 100)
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
	if _, err := user.Set(ctx, paidPlan); err != nil {
		t.Fatal(err)
	}
	dryRun := `{"key":"paid-release:backfill:owner","dry_run":true}`
	if code, got := call(uid, dryRun); code != http.StatusOK || got != reply("processing", 2, 16) {
		t.Fatalf("dry run = %d %v", code, got)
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
	// An owner being deleted or already erased is gone for good: 410, nothing released.
	if _, err := db.Raw.Collection("users").Doc(deleting).Set(ctx, paidPlan); err != nil {
		t.Fatal(err)
	}
	if _, err := db.Raw.Collection(docstore.MarkerCollection).Doc(deleting).Set(ctx, map[string]any{"status": "pending"}); err != nil {
		t.Fatal(err)
	}
	if err := h.Store.EraseQueue(ctx, erased); err != nil {
		t.Fatal(err)
	}
	for _, owner := range []string{deleting, erased} {
		if code, _ := call(owner, key); code != http.StatusGone {
			t.Fatalf("%s = %d, want 410", owner, code)
		}
	}
	var parked int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE uid=$1 AND ready_at='infinity'", deleting).Scan(&parked); err != nil || parked != 1 {
		t.Fatalf("deleting owner parked = %d, %v", parked, err)
	}
	if len(states) != 2 {
		t.Fatalf("a refused owner was counted: %v", states)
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
