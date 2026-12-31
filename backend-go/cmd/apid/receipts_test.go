package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"maps"
	"net/http"
	"os"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncreceipts"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// A Go Batch session status reaches the phone with the same JSON workerd's session-status
// route (and so Python's go_session.status) serves.
func TestSessionStatusKeepsTheWorkerdWire(t *testing.T) {
	speech := 1.25
	for _, u := range []sessionstore.UploadStatus{
		{JobID: "bp_go_failed", Status: "failed", Total: 1, Processed: 1, Failed: 1, SpeechSeconds: new(float64)},
		{JobID: "bp_go_a", Status: "processing", Files: 2, Total: 3, Processed: 1, Successful: 1, Lane: "fresh", PollAfter: 3000},
		{JobID: "bp_go_b", Status: "partial_failure", SpeechSeconds: &speech, Files: 1, Total: 2, Processed: 2, Successful: 1, Failed: 1, Lane: "backfill",
			Result: &sessionstore.UploadResult{SpeechDetectedNoText: true, New: []string{"c1"}, Updated: []string{}, Failed: 1, Total: 2, Errors: []string{}}},
		{JobID: "bp_go_c", Status: "processing", Total: 1, Lane: "fresh", Reason: "allowance_held", PollAfter: 300000},
	} {
		if got, want := wire(t, uploadStatus(u)), wire(t, u); !maps.EqualFunc(got, want, func(a, b any) bool { return fmt.Sprint(a) == fmt.Sprint(b) }) {
			t.Errorf("got %v\nwant %v", got, want)
		}
	}
}

func wire(t *testing.T, v any) map[string]any {
	t.Helper()
	raw, err := json.Marshal(v)
	var out map[string]any
	if err == nil {
		err = json.Unmarshal(raw, &out)
	}
	if err != nil {
		t.Fatal(err)
	}
	return out
}

// Read-only serving admits the receipt wait alone, as an approved cache read.
func TestReceiptsWaitSelection(t *testing.T) {
	selected, err := registeredUnits().resolve(ModeReadOnly, []string{synchttp.ReceiptsWaitName})
	if err != nil || len(selected) != 1 {
		t.Fatal(err)
	}
	routes := selected[0].Declaration.Routes
	if len(routes) != 1 || routes[0].Method != http.MethodPost || routes[0].Pattern != "/v2/sync-local-files/receipts/wait" ||
		routes[0].Policy.AuthActivity != apix.AuthReadOnly || !selected[0].readOnly(routes[0]) || !selected[0].needsRedis || !selected[0].needsDocs {
		t.Fatalf("selection %+v", selected[0])
	}
}

// receiptWaitRule stores receipt_long_poll in the emulator's flag store, admitting uid alone
// or nobody.
func receiptWaitRule(t *testing.T, bench docstoretest.Bench, uid string, admitted bool) {
	t.Helper()
	t.Setenv("OMI_FLAGS_FIRESTORE_PROJECT", os.Getenv("FIRESTORE_PROJECT"))
	t.Setenv("OMI_ENV_STAGE", "dev")
	allow := []string{}
	if admitted {
		allow = append(allow, uid)
	}
	doc := bench.Raw.Doc("omi_flags/" + synchttp.ReceiptLongPoll)
	if _, err := doc.Set(t.Context(), map[string]any{"active": true, "rollout_percentage": 0, "allow_uids": allow}); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if _, err := doc.Delete(context.WithoutCancel(t.Context())); err != nil {
			t.Error(err)
		}
	})
}

// checkReceiptWait drives POST /v2/sync-local-files/receipts/wait through the booted server.
// Off for the account, it is the unknown-route 404. On, a finished Go Batch handle with no
// session row reads Postgres, then its sync_http_jobs receipt, and falls back to the poll.
func checkReceiptWait(t *testing.T, client *http.Client, base, token, uid string, admitted bool) {
	t.Helper()
	handle := "bp_go_" + strings.Repeat("0c", 32)
	redis := redistest.Open(t, os.Getenv)
	if _, err := redis.Do(t.Context(), "SET", "dev:sync_receipt_done:"+uid+":"+handle, "1", "EX", "60"); err != nil {
		t.Fatal(err)
	}
	status, want := 404, `{"detail":"Not Found"}`
	if admitted {
		status, want = 200, `{"fallback":["`+handle+`"],"receipts":[]}`
	}
	req, err := http.NewRequestWithContext(t.Context(), http.MethodPost, base+"/v2/sync-local-files/receipts/wait", strings.NewReader(`{"job_ids":["`+handle+`"]}`))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-App-Version", "1.0.601")
	resp, err := client.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	got, err := io.ReadAll(resp.Body)
	if closeErr := resp.Body.Close(); err != nil || closeErr != nil || resp.StatusCode != status || strings.TrimSpace(string(got)) != want {
		t.Fatalf("receipts/wait: %d %s (%v, %v), want %d %s", resp.StatusCode, got, err, closeErr, status, want)
	}
}

// The poller uses a server-lifetime context. Postgres must interrupt a stuck
// read in time for the same wait to get a retry, without a Redis notification.
func TestReceiptPollRetriesAfterStatementTimeout(t *testing.T) {
	t.Setenv("APID_DATABASE_URL", audioDatabase(t))
	b := &batch{uploadObjects: &originalObjects{}}
	defer func() {
		if err := b.close(); err != nil {
			t.Error(err)
		}
	}()
	ctx := t.Context()
	if err := b.openUploads(ctx); err != nil {
		t.Fatal(err)
	}
	for name, pool := range map[string]*pgxpool.Pool{"audio": b.audioPool, "upload": b.uploadPool} {
		var timeout string
		if err := pool.QueryRow(ctx, "SHOW statement_timeout").Scan(&timeout); err != nil || timeout != "15s" {
			t.Fatalf("%s statement_timeout = %q, %v", name, timeout, err)
		}
	}

	redis := redistest.Open(t, os.Getenv)
	uid := redistest.Unique(t, "owner")
	handle := "bp_go_" + strings.Repeat("ab", 32)
	if _, err := b.audioPool.Exec(ctx, "INSERT INTO queue_tenants(uid) VALUES ($1)", uid); err != nil {
		t.Fatal(err)
	}
	if _, err := b.audioPool.Exec(ctx, `INSERT INTO session_chunks
		(uid,chunk_key,kind,capture_start_s,capture_end_s,state,upload_ids,settled_at)
		VALUES ($1,'chunk','external_upload',0,1,'silent',ARRAY[$2::text],now())`, uid, handle); err != nil {
		t.Fatal(err)
	}
	lock, err := b.uploadPool.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	unlock := sync.OnceFunc(func() {
		if rollbackErr := lock.Rollback(ctx); rollbackErr != nil {
			t.Error(rollbackErr)
		}
	})
	defer unlock()
	if _, err = lock.Exec(ctx, "LOCK TABLE session_chunks IN ACCESS EXCLUSIVE MODE"); err != nil {
		t.Fatal(err)
	}

	finished := sessionFinished(sessionstore.New(b.audioPool, b.jobs))
	first := true
	poller := syncreceipts.NewPoller(func(ctx context.Context, waited []syncreceipts.Session) ([]syncreceipts.Session, error) {
		done, err := finished(ctx, waited)
		if first {
			first = false
			if pgErr, ok := errors.AsType[*pgconn.PgError](err); !ok || pgErr.Code != "57014" || ctx.Err() != nil || len(done) != 0 {
				t.Errorf("locked Finished = %v, %v, context = %v", done, err, ctx.Err())
			}
			unlock()
		} else if err != nil || len(waited) != 65 || !slices.Equal(done, waited[64:]) {
			t.Errorf("retry after timeout with %d waits = %v, %v, want only the last handle", len(waited), done, err)
		}
		return done, err
	}, clock.System{})
	hub := syncreceipts.NewHub(redis, "dev", clock.System{})
	var loops sync.WaitGroup
	loopCtx, cancel := context.WithCancel(ctx)
	defer loops.Wait()
	defer cancel()
	loops.Go(func() { hub.Run(loopCtx) })
	loops.Go(func() { poller.Run(loopCtx) })
	for deadline := time.Now().Add(5 * time.Second); !hub.Subscribed(); time.Sleep(10 * time.Millisecond) {
		if time.Now().After(deadline) {
			t.Fatal("receipt hub never subscribed")
		}
	}
	waiter := syncreceipts.Waiter{Redis: redis, Hub: hub, Stage: "dev", Clock: clock.System{}, Sessions: poller}
	// The poller sorts these missing handles before the live one, so
	// the retry must reach the second query to wake this wait.
	ids := []string{handle}
	for i := range 64 {
		ids = append(ids, fmt.Sprintf("bp_go_%064x", i))
	}
	if got, err := waiter.Wait(ctx, apitest.CallForTest(t, uid), ids); err != nil || !slices.Equal(got, ids[:1]) {
		t.Fatalf("receipt after retry = %v, %v", got, err)
	}
}

// checkSessionReceipt seeds a pending Go Batch session upload, starts a wait on its handle,
// settles it mid-wait and expects the shared poller to answer with workerd's status well
// before the 20 s window. This fixture deliberately omits the workerd Redis wake.
func checkSessionReceipt(t *testing.T, client *http.Client, base, token, uid string) {
	t.Helper()
	ctx := t.Context()
	deps := &batch{}
	if err := deps.openQueue(ctx, true); err != nil {
		t.Fatal(err)
	}
	defer func() {
		if err := deps.close(); err != nil {
			t.Error(err)
		}
	}()
	store := sessionstore.New(deps.audioPool, deps.jobs)
	capture := float64(time.Now().Unix())
	key := session.Key(uid, capture, sha256.Sum256([]byte("receipt-wait")))
	if err := deps.jobs.Tenant(ctx, uid, func(sc *queue.Scope) error {
		_, _, err := store.Admit(ctx, sc.Admitting(), session.Chunk{UID: uid, Key: key, CaptureStart: capture, CaptureEnd: capture + 1,
			State: session.Pending, Route: session.GPU, Object: session.ObjectRef{URI: "gs://test/a", Generation: 7}})
		return err
	}); err != nil {
		t.Fatal(err)
	}
	handle := key.UploadID()
	type answer struct {
		status int
		body   []byte
		err    error
	}
	answered := make(chan answer, 1)
	start := time.Now()
	go func() {
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, base+"/v2/sync-local-files/receipts/wait", strings.NewReader(`{"job_ids":["`+handle+`"]}`))
		if err != nil {
			answered <- answer{err: err}
			return
		}
		req.Header.Set("Authorization", "Bearer "+token)
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-App-Version", "1.0.601")
		resp, err := client.Do(req)
		if err != nil {
			answered <- answer{err: err}
			return
		}
		body, err := io.ReadAll(resp.Body)
		answered <- answer{resp.StatusCode, body, errors.Join(err, resp.Body.Close())}
	}()
	// Let the wait subscribe and see the upload still pending, then settle it.
	time.Sleep(time.Second)
	select {
	case a := <-answered:
		t.Fatalf("wait answered before the session finished: %d %s %v", a.status, a.body, a.err)
	default:
	}
	if _, err := deps.audioPool.Exec(ctx, "UPDATE session_chunks SET state='failed' WHERE uid=$1 AND chunk_key=$2", uid, string(key)); err != nil {
		t.Fatal(err)
	}
	a := <-answered
	if a.err != nil || a.status != http.StatusOK || time.Since(start) > 10*time.Second {
		t.Fatalf("session receipt: %d %s %v after %v", a.status, a.body, a.err, time.Since(start))
	}
	var got struct {
		Receipts []map[string]any `json:"receipts"`
		Fallback []string         `json:"fallback"`
	}
	if err := json.Unmarshal(a.body, &got); err != nil || len(got.Receipts) != 1 || len(got.Fallback) != 0 {
		t.Fatalf("session receipt body %s (%v)", a.body, err)
	}
	var workerd sessionstore.UploadStatus
	if err := deps.jobs.Tenant(ctx, uid, func(sc *queue.Scope) error {
		var err error
		workerd, err = store.Status(ctx, sc.Admitting(), handle)
		return err
	}); err != nil || workerd.Status != "failed" {
		t.Fatalf("workerd status %+v %v", workerd, err)
	}
	if want := wire(t, workerd); !maps.EqualFunc(got.Receipts[0], want, func(a, b any) bool { return fmt.Sprint(a) == fmt.Sprint(b) }) {
		t.Fatalf("receipt %v\nworkerd %v", got.Receipts[0], want)
	}
}

// awaitReady polls /readyz: the receipt hub subscribes once the server is serving.
func awaitReady(t *testing.T, client *http.Client, url string) {
	t.Helper()
	for deadline := time.Now().Add(10 * time.Second); ; time.Sleep(50 * time.Millisecond) {
		req, err := http.NewRequestWithContext(t.Context(), http.MethodGet, url, http.NoBody)
		if err != nil {
			t.Fatal(err)
		}
		resp, err := client.Do(req)
		if err == nil {
			err = resp.Body.Close()
			if err == nil && resp.StatusCode == http.StatusOK {
				return
			}
		}
		if time.Now().After(deadline) {
			t.Fatalf("not ready: %v", err)
		}
	}
}

// checkFullWindow holds a wait for the whole 20 s window through the real server: the route
// deadline (default_method, 2 min) must let the empty 200 through after it.
func checkFullWindow(t *testing.T, base, token string) {
	t.Helper()
	req, err := http.NewRequestWithContext(t.Context(), http.MethodPost, base+"/v2/sync-local-files/receipts/wait", strings.NewReader(`{"job_ids":["bp_never_finishes"]}`))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer "+token)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-App-Version", "1.0.601")
	start := time.Now()
	resp, err := (&http.Client{Timeout: 40 * time.Second}).Do(req)
	if err != nil {
		t.Fatal(err)
	}
	body, err := io.ReadAll(resp.Body)
	err = errors.Join(err, resp.Body.Close())
	elapsed := time.Since(start)
	if err != nil || resp.StatusCode != http.StatusOK || strings.TrimSpace(string(body)) != `{"fallback":[],"receipts":[]}` ||
		elapsed < syncreceipts.Window-time.Second {
		t.Fatalf("full window: %d %s (%v) after %v", resp.StatusCode, body, err, elapsed)
	}
	t.Logf("empty wait answered 200 after %v", elapsed.Round(time.Millisecond))
}
