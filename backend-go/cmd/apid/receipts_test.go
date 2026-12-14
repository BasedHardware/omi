package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"net/http"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// A Go Batch session status reaches the phone with the same JSON workerd's session-status
// route (and so Python's go_session.status) serves.
func TestSessionStatusKeepsTheWorkerdWire(t *testing.T) {
	for _, u := range []sessionstore.UploadStatus{
		{JobID: "bp_go_a", Status: "processing", Files: 2, Total: 3, Processed: 1, Successful: 1, Lane: "fresh", PollAfter: 3000},
		{JobID: "bp_go_b", Status: "partial_failure", Files: 1, Total: 2, Processed: 2, Successful: 1, Failed: 1, Lane: "backfill",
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
