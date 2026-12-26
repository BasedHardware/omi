package userstailstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

type actionCase struct {
	Reads  int64           `json:"reads"`
	Kind   string          `json:"kind"`
	Name   string          `json:"name"`
	Query  string          `json:"query"`
	Media  string          `json:"media"`
	Retry  string          `json:"retry"`
	Body   json.RawMessage `json:"body"`
	Calls  []string        `json:"calls"`
	Seed   map[string]doc  `json:"seed"`
	Docs   map[string]doc  `json:"docs"`
	Status int             `json:"status"`
	Reply  doc             `json:"reply"`
}

func TestAccountActions(t *testing.T) {
	raw, err := os.ReadFile("../../../parity/port_goldens/deletion_actions.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []actionCase
	if err = json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	for _, c := range cases {
		t.Run(c.Kind+"/"+c.Name, func(t *testing.T) { replayAction(t, c) })
	}
}

func replayAction(t *testing.T, c actionCase) {
	t.Helper()
	const uid = "uid-test-purge"
	var reads atomic.Int64
	b := deletionBench(t, &reads)
	seedPurge(t, b, c.Seed)
	locks := redistest.Open(t, os.Getenv)
	key := "sync_job_lock:account-deletion:" + uid
	if strings.HasPrefix(c.Name, "locked") {
		ok, err := locks.SetNX(t.Context(), key, "peer", time.Minute)
		if err != nil || !ok {
			t.Fatal("lock", err)
		}
	}
	var seq int
	s := Store{Docs: b.Store, Redis: locks, Clock: clock.Fixed{T: time.Date(2024, 1, 1, 0, 0, 0, 0, time.UTC)}, SessionID: func() string { seq++; return fmt.Sprintf("%032x", seq) }}
	calls := []string{}
	effect := func(label string) func(context.Context, apix.Call) error {
		return func(_ context.Context, call apix.Call) error {
			if call.Tenant() != uid {
				t.Error("unexpected tenant")
			}
			calls = append(calls, label)
			if strings.HasSuffix(c.Name, label+"_failure") || label == "billing" && (c.Name == "grace_fail" || c.Name == "immediate_failure" || c.Name == "failed") {
				return errors.New("local failure")
			}
			return nil
		}
	}
	a := AccountActions{Store: s, GraceDays: 14, CancelBilling: effect("billing"), RevokeTokens: effect("revoke"), DeleteCredentials: effect("credentials"), Enqueue: func(ctx context.Context, call apix.Call, id string) error {
		if id == "" {
			t.Error("missing job")
		}
		if c.Name == "dispatch_failed" {
			calls = append(calls, "enqueue")
			return errors.New("local failure")
		}
		return effect("enqueue")(ctx, call)
	}}
	h := apitest.Open(t, userstail.DeletionUnit(a), apitest.Deps{Gate: gate{b}, Limiter: apitest.Unlimited{}}).Handler()
	method, path, auth := "POST", "restore-account", apitest.Bearer(uid)
	switch c.Kind {
	case "wipe":
		path, auth = "account-deletion-wipes/run", "Bearer "+apitest.TestOIDCIdentity
	case "delete":
		method, path = "DELETE", "delete-account"
	}
	req := httptest.NewRequestWithContext(t.Context(), method, "/v1/users/"+path+c.Query, bytes.NewReader(c.Body))
	if c.Name != "noauth" {
		req.Header.Set("Authorization", auth)
	}
	req.Header.Set("Content-Type", "application/json")
	if c.Name == "terminal" {
		req.Header.Set("X-CloudTasks-TaskRetryCount", "99")
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	t.Logf("Firestore reads Python %d Go %d", c.Reads, reads.Load())
	value, locked, err := locks.Get(t.Context(), key)
	if err != nil || locked != (strings.HasPrefix(c.Name, "locked")) || locked && value != "peer" {
		t.Fatal("unexpected lock", err)
	}
	if locked {
		if _, err = locks.Do(t.Context(), "DEL", key); err != nil {
			t.Fatal(err)
		}
	}
	var reply doc
	if err = json.Unmarshal(w.Body.Bytes(), &reply); err != nil {
		t.Fatalf("%d %s", w.Code, w.Body)
	}
	if c.Kind == "wipe" && strings.HasPrefix(c.Name, "evidence_") {
		t.Logf("unported %s/%s: Python %d, Go %d", c.Kind, c.Name, c.Status, w.Code)
		comparePurge(t, "reply", purgeReply{w.Code, reply, w.Header().Get("Content-Type")}, purgeReply{500, doc{"status": "retry"}, "application/json"})
		comparePurge(t, "effects", calls, c.Calls)
		comparePurge(t, "documents", purgeDump(t, b), c.Seed)
		return
	}
	if pendingAction(c) {
		t.Logf("unported %s/%s: Python %d, Go %d", c.Kind, c.Name, c.Status, w.Code)
		checkDeferred(t, c, w.Code, calls, purgeDump(t, b))
		return
	}
	comparePurge(t, "reply", purgeReply{w.Code, reply, w.Header().Get("Content-Type")}, purgeReply{c.Status, c.Reply, c.Media})
	comparePurge(t, "retry", w.Header().Get("Retry-After"), c.Retry)
	comparePurge(t, "calls", calls, c.Calls)
	docs := purgeDump(t, b)
	for k, row := range docs {
		if strings.HasPrefix(k, "batch_pipeline_privacy/") && row["go_revision"] != nil {
			if _, ok := row["go_revision"].(time.Time); !ok {
				t.Fatal("bad revision")
			}
			row["go_revision"] = "<commit>"
		}
	}
	for _, row := range c.Docs {
		seedTypes(row)
	}
	comparePurge(t, "documents", docs, c.Docs)
}

func pendingAction(c actionCase) bool {
	switch c.Kind + "/" + c.Name {
	case "wipe/held", "wipe/due", "wipe/stale", "wipe/billing_failed", "wipe/terminal", "delete/erase_now", "delete/dispatch_failed", "restore/restored", "restore/held", "restore/incomplete":
		return true
	}
	return false
}

func checkDeferred(t *testing.T, c actionCase, status int, calls []string, docs map[string]doc) {
	t.Helper()
	if c.Name == "dispatch_failed" {
		if status != c.Status || docs["account_deletions/uid-test-purge"]["wipe_status"] != "pending" {
			t.Fatal("lost pending intent")
		}
		comparePurge(t, "effects", calls, c.Calls)
		return
	}
	if status != 500 && status != 503 {
		t.Fatalf("unexpected admission %d", status)
	}
	if c.Name == "incomplete" {
		comparePurge(t, "effects", calls, c.Calls)
		marker := docs["account_deletions/uid-test-purge"]
		if marker["grace_actions_complete"] != true || marker["wipe_status"] != graceStatus {
			t.Fatal("incomplete restore")
		}
		return
	}
	comparePurge(t, "effects", calls, []string{})
	comparePurge(t, "unchanged", docs, c.Seed)
}

func TestDeletionOutsideProduction(t *testing.T) {
	entries, err := filepath.Glob("../../../deploy/apid/routes/*.txt")
	if err != nil || len(entries) == 0 {
		t.Fatal("routes", err)
	}
	paths := []string{"account-actions", "/v1/conversations/deletion-batch-purges/run"}
	for _, r := range userstail.DeletionUnit(nil).Routes {
		paths = append(paths, r.Pattern)
	}
	for _, p := range append(entries, "../../../deploy/apid/templates/apid.yaml") {
		data, e := os.ReadFile(p)
		if e != nil {
			t.Fatal(e)
		}
		for _, s := range paths {
			if bytes.Contains(data, []byte(s)) {
				t.Errorf("%s includes %s", p, s)
			}
		}
	}
}
