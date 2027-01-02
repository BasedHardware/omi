package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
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

// The request header says when the server first accepted held audio. The body may not, and other audio has no such time.
func TestHeldAudioAdmissionKeepsWhenItWasAccepted(t *testing.T) {
	t.Parallel()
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
	held := session.Metadata{EngineEpoch: 1, HoldContent: content, HoldPeriod: "2026-12", HoldRelease: "conversion"}
	post := func(meta session.Metadata) int {
		t.Helper()
		body, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "backfill", Keys: []session.IdempotencyKey{key},
			ContentID: content, Chunks: []sessionAudioWire{{Bytes: audio, Capture: capture, Route: session.GPU, Meta: meta}}})
		if err != nil {
			t.Fatal(err)
		}
		resp := httptest.NewRecorder()
		request := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, bytes.NewReader(body))
		request.Header.Set(sessionCaptureHeader, base64.RawURLEncoding.EncodeToString([]byte(`{"hold_accepted_at":"2026-12-01T09:30:00+00:00"}`)))
		edge.admit(resp, request, sessionOwnerProof{uid: uid, allowance: &session.AllowanceClaim{Funded: true, Period: now.Format("2006-01")}})
		return resp.Code
	}
	inBody := held
	inBody.HoldAcceptedAt = &accepted
	if code := post(inBody); code != http.StatusUnprocessableEntity {
		t.Fatalf("the body set the time: %d", code)
	}
	if code := post(held); code != http.StatusOK {
		t.Fatalf("held audio: %d", code)
	}
	var stored time.Time
	if err := pool.QueryRow(t.Context(), `SELECT (metadata->>'hold_accepted_at')::timestamptz FROM session_chunks WHERE uid=$1 AND chunk_key=$2`,
		uid, string(key)).Scan(&stored); err != nil || !stored.Equal(accepted) {
		t.Fatalf("stored %v, want %v: %v", stored, accepted, err)
	}
}
