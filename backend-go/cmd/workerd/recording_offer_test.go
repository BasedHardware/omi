package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestRecordingOfferSignedPrivacy(t *testing.T) {
	store, privacy, pool, _ := openSessionHTTPTestStores(t)
	t.Setenv("SYNC_PART_CUSTODY", "true")
	edge := sessionHTTP{store: store, secret: []byte("synthetic-edge-key-at-least-32-bytes"), clock: clock.Fixed{T: time.Unix(100, 0)}}
	mux := http.NewServeMux()
	edge.mount(mux)
	post := func(want int) {
		const path = "/internal/batch/recording-offer"
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, path, strings.NewReader(`{"edges":[1,1.02,1.04],"trusted":true,"windows":[{"id":"a","start":1,"end":1.04}]}`))
		subject := base64.RawURLEncoding.EncodeToString([]byte("owner")) + ":125"
		mac := hmac.New(sha256.New, edge.secret)
		mac.Write([]byte("POST\n" + path + "\n" + subject))
		req.Header.Set("X-Omi-Session-Owner", subject+"."+base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, req)
		if w.Code != want {
			t.Fatalf("got %d want %d", w.Code, want)
		}
	}
	exec := func(sql string) {
		t.Helper()
		if _, err := pool.Exec(t.Context(), sql); err != nil {
			t.Fatal(err)
		}
	}
	exec(`INSERT INTO session_privacy_purges(uid,conversation_id,fenced_at,finished_at)
    VALUES ('owner','chunk/' || repeat('a',64),now(),now())`)
	post(200)
	if err := privacy.EnqueueConversation(t.Context(), "owner", "other"); err != nil {
		t.Fatal(err)
	}
	post(409)
	exec(`UPDATE session_privacy_purges SET fenced_at=now(),finished_at=now() WHERE conversation_id='other'`)
	post(409) // Unknown conversation bounds still fail closed.
	exec(`UPDATE session_privacy_purges SET capture_start_s=1.01,capture_end_s=2 WHERE conversation_id='other'`)
	post(409)
	exec(`UPDATE session_privacy_purges SET capture_start_s=3,capture_end_s=4 WHERE conversation_id='other'`)
	post(200)
}
