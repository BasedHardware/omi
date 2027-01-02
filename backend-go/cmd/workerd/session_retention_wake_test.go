package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/cloudtasks/v2"
	"google.golang.org/api/idtoken"
	"google.golang.org/api/option"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchfollow"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRetentionRejectsStaleWake(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"re-mark", "owner-changed", "deleted"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			ctx := t.Context()
			p := newRetentionProbe(t)
			p.settle()
			for range 2 {
				if err := p.publish(); err != nil {
					t.Fatal(err)
				}
			}
			p.tick()
			// Stage with a stopped dispatcher. SQL must still own the wake.
			if err := p.runtime.summarize(ctx); err != nil {
				t.Fatal(err)
			}
			jobs, err := p.db.Raw.Collection("sync_reprocess_outbox").Documents(ctx).GetAll()
			if err != nil || len(jobs) != 1 || p.count("SELECT count(*) FROM sessions WHERE summary_at IS NULL") != 1 {
				t.Fatalf("staging: %d %v", len(jobs), err)
			}
			p.setRetention(true, false)
			old := p.operation
			p.unmark()
			ref := p.db.Raw.Doc("users/" + p.uid + "/conversations/recording")
			snap, err := ref.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			if err = p.store.RecordRetention(ctx, p.uid, "recording", old, snap.UpdateTime, false); !errors.Is(err, queue.ErrState) {
				t.Fatalf("old apply reopened: %v", err)
			}
			switch mode {
			case "re-mark":
				p.setRetention(true, nil)
				if err = p.store.RecordRetention(ctx, p.uid, "recording", old, snap.UpdateTime, true); err == nil {
					t.Fatal("stale undo reopened a new mark")
				}
			case "deleted", "owner-changed":
				row := snap.Data()
				if mode == "deleted" {
					row["deleted"] = true
				} else {
					row["record_lane_owner"] = "other"
				}
				if _, err = ref.Set(ctx, row); err != nil {
					t.Fatal(err)
				}
			}
			var calls atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { calls.Add(1); w.WriteHeader(http.StatusNoContent) }))
			defer server.Close()
			client, err := cloudtasks.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			const handler = "https://example.org/v2/sync-jobs/run"
			p.runtime.outbox.Tasks = &batchfollow.NamedTasks{Client: client, Project: "test", Location: "region"}
			p.runtime.outbox.Policy.Default = batchfollow.Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
			force := func() {
				p.scope(func(a queue.Admitting) error {
					return p.store.Summarize(ctx, a, p.summaryTarget(), time.Now().Add(24*time.Hour), p.runtime.outbox)
				})
			}
			force()
			if calls.Load() != 0 {
				t.Fatal("stale dispatch")
			}
			if mode == "re-mark" {
				p.unmark()
				force()
				force()
				if calls.Load() != 1 {
					t.Fatalf("eligible dispatches %d", calls.Load())
				}
			}
		})
	}
}

func TestRecordRetentionPrivacyWriterOnly(t *testing.T) {
	t.Parallel()
	f := openRecordFixture(t, nil)
	mux := http.NewServeMux()
	auth := batchComputeEndpoint{caller: authorizeBatchCompute(func(_ context.Context, token, aud string) (*idtoken.Payload, error) {
		if aud != "worker-audience" {
			t.Fatal("wrong audience")
		}
		return &idtoken.Payload{Issuer: "accounts.google.com", Subject: token}, nil
	}, "worker-audience", "privacy")}
	registerRecordRetention(mux, auth, f.store)
	for _, tc := range []struct {
		token, action string
		want          int
	}{{"", "block", 401}, {"compute", "block", 403}, {"privacy", "unknown", 400}, {"privacy", "block", 204}, {"privacy", "block", 204}} {
		body := `{"version":1,"uid":"record-owner","conversation_id":"recording","action":"` + tc.action + `","operation_at":"2026-12-20T20:00:00Z","document_version":"2026-12-19T20:00:00Z"}`
		r := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionPrivacyPath+"/record-retention", strings.NewReader(body))
		if tc.token != "" {
			r.Header.Set("Authorization", "Bearer "+tc.token)
		}
		w := httptest.NewRecorder()
		mux.ServeHTTP(w, r)
		if w.Code != tc.want {
			t.Fatalf("%s %s status %d", tc.token, tc.action, w.Code)
		}
	}
	if f.count("SELECT count(*) FROM session_record_retention WHERE blocked AND generation=1") != 1 {
		t.Fatal("replay changed generation")
	}
	if f.admit(sessionRecordWire{Kind: session.NativeRecord, RecordRanges: f.ranges, Finish: &f.finish}) != http.StatusOK {
		t.Fatal("lost custody")
	}
	if leases, err := f.store.Claim(t.Context(), session.GPU, 1, 400, time.Minute); err != nil || len(leases) != 0 {
		t.Fatalf("pre-blocked claim %d %v", len(leases), err)
	}
}

type summaryPayload struct {
	Key   string `json:"key"`
	Token string `json:"task_token"`
}

func readSummaryPayload(t *testing.T, req *http.Request) summaryPayload {
	t.Helper()
	var request struct {
		Task struct {
			HTTPRequest struct {
				Body []byte `json:"body"`
			} `json:"httpRequest"`
		} `json:"task"`
	}
	var payload summaryPayload
	if err := json.NewDecoder(req.Body).Decode(&request); err != nil {
		t.Error(err)
		return payload
	}
	if err := json.Unmarshal(request.Task.HTTPRequest.Body, &payload); err != nil || payload.Key == "" || payload.Token == "" {
		t.Errorf("invalid summary payload: %v", err)
	}
	return payload
}

func TestRetentionSummaryIdentity(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"revision", "undo"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			p := newRetentionProbe(t)
			ctx := t.Context()
			p.settle()
			for range 2 {
				if err := p.publish(); err != nil {
					t.Fatal(err)
				}
			}
			p.tick()
			poll := func() sessionstore.SummaryTarget {
				targets, err := p.store.SummaryTargets(ctx, time.Now().Add(time.Hour), 5)
				if err != nil || len(targets) != 1 {
					t.Fatalf("summary targets %v %v", targets, err)
				}
				return targets[0]
			}
			old := poll()
			if err := p.runtime.summarize(ctx); err != nil {
				t.Fatal(err)
			}
			jobs, err := p.db.Raw.Collection("sync_reprocess_outbox").Documents(ctx).GetAll()
			if err != nil || len(jobs) != 1 {
				t.Fatalf("staging %d %v", len(jobs), err)
			}
			ref := jobs[0].Ref
			token, ok := jobs[0].Data()["task_token"].(string)
			if !ok || token == "" {
				t.Fatal("no staged token")
			}
			if mode == "revision" {
				if _, err = p.pool.Exec(ctx, "UPDATE sessions SET revision=revision+1,flushed=flushed+1 WHERE uid=$1 AND session_id=$2", p.uid, p.sid); err != nil {
					t.Fatal(err)
				}
			} else {
				p.setRetention(true, nil)
				p.unmark()
			}
			fresh := poll()
			if fresh == old {
				t.Fatal("poll returned stale identity")
			}
			var count atomic.Int32
			var received atomic.Pointer[summaryPayload]
			sink := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				payload := readSummaryPayload(t, r)
				received.Store(&payload)
				count.Add(1)
				w.WriteHeader(http.StatusNoContent)
			}))
			defer sink.Close()
			client, err := cloudtasks.NewService(ctx, option.WithEndpoint(sink.URL+"/"), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			const handler = "https://example.org/v2/sync-jobs/run"
			p.runtime.outbox.Tasks = &batchfollow.NamedTasks{Client: client, Project: "test", Location: "region"}
			p.runtime.outbox.Policy.Default = batchfollow.Dispatch{Queue: "queue", Handler: handler, Audience: handler, InvokerSA: "tasks@example.org"}
			dispatch := func(target sessionstore.SummaryTarget) {
				p.scope(func(a queue.Admitting) error {
					return p.store.Summarize(ctx, a, target, time.Now().Add(24*time.Hour), p.runtime.outbox)
				})
			}
			r, w := p.traceR.Load(), p.traceW.Load()
			dispatch(old)
			dispatch(old)
			if count.Load() != 0 || p.traceR.Load() != r || p.traceW.Load() != w {
				t.Fatal("stale poll reached Firestore or sink")
			}
			dispatch(fresh)
			dispatch(old)
			dispatch(fresh)
			current, err := ref.Get(ctx)
			if err != nil {
				t.Fatal(err)
			}
			got := received.Load()
			if count.Load() != 1 || got == nil || got.Key != ref.ID || got.Token == token || got.Token != current.Data()["task_token"] || current.Data()["go_session_revision"] != fresh.Revision || current.Data()["go_retention_generation"] != fresh.Generation {
				t.Fatalf("wrong summary identity or count %d", count.Load())
			}
		})
	}
}
