package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Released audio may say when the server first accepted it; other audio may not.
func TestHeldAudioAdmissionKeepsWhenItWasAccepted(t *testing.T) {
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	now := time.Date(2026, 12, 20, 0, 0, 0, 0, time.UTC)
	db := docstoretest.Open(t)
	if _, err := db.Raw.Collection("users").Doc("owner").Set(t.Context(), map[string]any{}); err != nil {
		t.Fatal(err)
	}
	store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.Fixed{T: now}}
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.AdmitPrepared}
	const uid, capture = "owner", 100.0
	audio := silentSessionWAV()
	key := session.Key(uid, capture, sha256.Sum256(audio))
	content := string(session.Key(uid, capture, sha256.Sum256([]byte("raw"))))
	accepted := time.Date(2026, 12, 1, 9, 30, 0, 0, time.UTC)
	post := func(meta session.Metadata) int {
		t.Helper()
		meta.EngineEpoch, meta.HoldAcceptedAt = 1, &accepted
		body, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "backfill", Keys: []session.IdempotencyKey{key},
			ContentID: content, Chunks: []sessionAudioWire{{Bytes: audio, Capture: capture, Route: session.GPU, Meta: meta}}})
		if err != nil {
			t.Fatal(err)
		}
		resp := httptest.NewRecorder()
		edge.admit(resp, httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)),
			sessionOwnerProof{uid: uid, allowance: &session.AllowanceClaim{Funded: true, Period: now.Format("2006-01")}})
		return resp.Code
	}
	if code := post(session.Metadata{}); code != http.StatusUnprocessableEntity {
		t.Fatalf("audio that was never held: %d", code)
	}
	if code := post(session.Metadata{HoldContent: content, HoldPeriod: "2026-12", HoldRelease: "conversion"}); code != http.StatusOK {
		t.Fatalf("held audio: %d", code)
	}
	var stored time.Time
	if err := pool.QueryRow(t.Context(), `SELECT (metadata->>'hold_accepted_at')::timestamptz FROM session_chunks WHERE uid=$1 AND chunk_key=$2`,
		uid, string(key)).Scan(&stored); err != nil || !stored.Equal(accepted) {
		t.Fatalf("stored %v, want %v: %v", stored, accepted, err)
	}
}
