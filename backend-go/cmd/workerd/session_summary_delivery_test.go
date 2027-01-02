package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"testing/fstest"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestSummaryCohortProjectedRevision(t *testing.T) {
	t.Parallel()
	projection := fstest.MapFS{}
	if got := readSummaryRevision(projection, slog.Default()); got != "" {
		t.Fatal("unmounted projection must leave measurement disabled", got)
	}
	valid := strings.Repeat("a1", 20)
	for rev, want := range map[string]string{"": "", "untrusted": "", valid: valid} {
		projection["revision"] = &fstest.MapFile{Data: []byte(rev)}
		if got := readSummaryRevision(projection, slog.Default()); got != want {
			t.Fatal("unexpected projection result", got)
		}
	}
}

func TestSummaryDeliveryRequiresMatchingObligation(t *testing.T) {
	t.Parallel()
	store, privacy, pool, q := openSessionHTTPTestStores(t)
	ctx := t.Context()
	_, err := pool.Exec(ctx, `INSERT INTO queue_tenants(uid) VALUES ('owner'),('other');
	INSERT INTO sessions(uid,session_id,conversation_id,capture_start_s,capture_end_s,summary_obligated_at,summary_obligated_rev)
	VALUES ('owner','sid','cid',100,101,now()-interval '4 minutes','first')`)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Now().UTC()
	edge := sessionHTTP{store: store, admitUpload: privacy.AdmitPrepared, queue: q, secret: []byte("synthetic-edge-key-at-least-32-bytes"), clock: clock.Fixed{T: now}}
	mux := http.NewServeMux()
	edge.mount(mux)
	post := func(owner, cid string, at time.Time, status int, want bool) {
		t.Helper()
		body := `{"session_id":"sid","conversation_id":"` + cid + `","committed_at":"` + at.Format(time.RFC3339Nano) + `"}`
		req := httptest.NewRequestWithContext(ctx, http.MethodPost, summaryDeliveryPath, strings.NewReader(body))
		if owner != "" {
			subject := base64.RawURLEncoding.EncodeToString([]byte(owner)) + ":" + strconv.FormatInt(now.Unix()+30, 10)
			mac := hmac.New(sha256.New, edge.secret)
			mac.Write([]byte(http.MethodPost + "\n" + summaryDeliveryPath + "\n" + subject))
			req.Header.Set("X-Omi-Session-Owner", subject+"."+base64.RawURLEncoding.EncodeToString(mac.Sum(nil)))
		}
		resp := httptest.NewRecorder()
		mux.ServeHTTP(resp, req)
		if resp.Code != status || status == http.StatusOK && strings.TrimSpace(resp.Body.String()) != `{"recorded":`+strconv.FormatBool(want)+`}` {
			t.Fatalf("got %d %s", resp.Code, resp.Body.String())
		}
	}
	post("owner", "cid", now, http.StatusNotFound, false)
	store.SummaryRevision = "next"
	post("", "cid", now, http.StatusUnauthorized, false)
	post("other", "cid", now, http.StatusOK, false)
	post("owner", "wrong", now, http.StatusOK, false)
	post("owner", "cid", now.Add(-time.Hour), http.StatusOK, false)
	post("owner", "cid", now.Add(time.Hour), http.StatusOK, false)
	post("owner", "cid", now.Add(-time.Minute), http.StatusOK, true)
	post("owner", "cid", now, http.StatusOK, false)
}
