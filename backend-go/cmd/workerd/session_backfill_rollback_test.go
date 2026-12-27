package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// This test also compiles with the pre-close worker and only migration 029 added.
func TestBackfillRollbackAdmission(t *testing.T) {
	ctx := t.Context()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	edge := sessionHTTP{queue: q, store: store, intake: session.Intake{Queue: q, Store: store}, admitUpload: privacy.AdmitPrepared}
	const uid = "owner"
	now := time.Date(2026, 12, 20, 0, 0, 0, 0, time.UTC)
	db := docstoretest.Open(t)
	if _, err := db.Raw.Collection("users").Doc(uid).Set(ctx, map[string]any{}); err != nil {
		t.Fatal(err)
	}
	store.Plans = &sessionstore.PlanReader{Docs: db.Store, Clock: clock.Fixed{T: now}}
	audio := silentSessionWAV()
	keys := []session.IdempotencyKey{session.Key(uid, 100, sha256.Sum256(audio))}
	content := strings.Repeat("c", 64)
	if _, err := pool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ('owner')"); err != nil {
		t.Fatal(err)
	}
	if _, err := pool.Exec(ctx, "INSERT INTO session_backfill_closures(uid,content_id,handle) VALUES ($1,$2,$3)", uid, content, session.UploadHandle(keys)); err != nil {
		t.Fatal(err)
	}
	post := func(id string) int {
		body, err := json.Marshal(sessionAdmissionWire{Version: 1, Files: 1, Lane: "backfill", ContentID: id, Keys: keys,
			Chunks: []sessionAudioWire{{Bytes: audio, Capture: 100, Route: session.GPU, Meta: session.Metadata{EngineEpoch: 1, HoldContent: id, HoldPeriod: "2026-12"}}}})
		if err != nil {
			t.Fatal(err)
		}
		w := httptest.NewRecorder()
		edge.admit(w, httptest.NewRequestWithContext(ctx, http.MethodPost, sessionAdmissionPath, bytes.NewReader(body)), sessionOwnerProof{uid: uid, allowance: &session.AllowanceClaim{Funded: true, Period: now.Format("2006-01")}})
		return w.Code
	}
	if code := post(content); code != http.StatusServiceUnavailable {
		t.Fatalf("expected one store refusal, got %d", code)
	}
	var n int
	if err := pool.QueryRow(ctx, "SELECT count(*) FROM session_chunks WHERE uid=$1", uid).Scan(&n); err != nil || n != 0 {
		t.Fatalf("closed attempt changed chunks: %d, %v", n, err)
	}
	if status := post(strings.Repeat("b", 64)); status != http.StatusOK {
		t.Fatalf("unrelated content: %d", status)
	}
}
