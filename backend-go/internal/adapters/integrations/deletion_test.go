package integrations

import (
	"context"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/grpc/codes"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/integrationfanout"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

const (
	conversationPath = "users/owner/conversations/conversation"
	tombstonePath    = "users/owner/deleted_conversations/conversation"
)

func setRow(t *testing.T, bench docstoretest.Bench, path string, row map[string]any) {
	t.Helper()
	if _, err := bench.Raw.Doc(path).Set(t.Context(), row); err != nil {
		t.Fatal(err)
	}
}

func TestConversationDeletionAfterLookupAndReplay(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"deleted", "is_deleted", "v3_owner_deleted", "v3_text_erased", "marker", "missing"} {
		t.Run(mode, func(t *testing.T) {
			t.Parallel()
			bench := docstoretest.Open(t)
			setRow(t, bench, conversationPath, map[string]any{"status": "completed"})
			server := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { t.Error("suppressed request reached receiver") }))
			defer server.Close()
			sender := testSender(t, server, 5*time.Second)
			lookup := sender.lookup
			lookups := 0
			sender.lookup = func(ctx context.Context, network, host string) ([]netip.Addr, error) {
				lookups++
				switch mode {
				case "missing":
					if _, err := bench.Raw.Doc(conversationPath).Delete(ctx); err != nil {
						t.Fatal(err)
					}
				case "marker":
					setRow(t, bench, tombstonePath, map[string]any{})
				default:
					setRow(t, bench, conversationPath, map[string]any{mode: true})
				}
				return lookup(ctx, network, host)
			}
			store := Receipts{Store: bench.Store}
			service := integrationfanout.Service{Sender: sender, Conversations: store, Receipts: store}
			event := integrationfanout.Event{ConversationID: "conversation", Revision: 1}
			targets := []integrationfanout.Target{target("", server.URL), target("app", server.URL)}
			for i, want := range []int{2, 0} {
				// Simulate a restart after receipt commit, even if the source is restored.
				if i == 1 {
					setRow(t, bench, conversationPath, map[string]any{"status": "completed"})
					if _, err := bench.Raw.Doc(tombstonePath).Delete(t.Context()); err != nil {
						t.Fatal(err)
					}
				}
				guard := queuetest.Guarded(t, "owner", "job")
				report, err := service.DeliverGuarded(t.Context(), guard, event, targets, integrationfanout.Budget{Number: i + 1, Final: true})
				if err != nil || report.Suppressed != want || report.Dropped || len(report.Attempts)+len(report.Recovered) != 0 || lookups != 1 {
					t.Fatalf("delivery %d: %+v, lookups=%d, err=%v", i, report, lookups, err)
				}
				for _, dst := range targets {
					id := integrationfanout.Receipt{ConversationID: event.ConversationID, Revision: 1, AppID: dst.AppID}
					got, err := store.Read(t.Context(), guard, event, []integrationfanout.Receipt{id})
					if err != nil || got[id].Disposition != integrationfanout.Suppressed || got[id].Pending != nil {
						t.Fatalf("suppression receipt: %+v, %v", got, err)
					}
				}
			}
		})
	}
}

func TestConversationDeletedBetweenDestinationsOrOnRetry(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name             string
		status, attempts int
		tail             bool
	}{
		{"after acceptance", 200, 1, true}, {"after transient", 503, 1, true}, {"on retry", 503, 2, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			bench := docstoretest.Open(t)
			var calls atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if calls.Add(1) != 1 || r.URL.Path != "/first" {
					t.Error("delivery after deletion")
				}
				if _, err := bench.Raw.Doc(tombstonePath).Set(r.Context(), map[string]any{"deleted": true}); err != nil {
					t.Error(err)
				}
				w.WriteHeader(tc.status)
			}))
			defer server.Close()
			targets := []integrationfanout.Target{target("app", server.URL+"/first")}
			if tc.tail {
				targets = append(targets, target("", server.URL+"/second"), target("last", server.URL+"/last"))
			}
			var suppressed atomic.Int32
			h := startObservedFanout(t, bench, server, finalizer{targets: targets, observe: func(r integrationfanout.Report) {
				suppressed.Add(int32(r.Suppressed))
			}})
			enqueue(t, h, "1", "conversation")
			job := h.Settled("1")
			want := len(targets)
			if tc.status == 200 {
				want--
			}
			if job.State != queue.StateCompleted || job.Attempts != tc.attempts || calls.Load() != 1 || int(suppressed.Load()) != want {
				t.Fatalf("job=%+v sends=%d suppressed=%d", job, calls.Load(), suppressed.Load())
			}
		})
	}
}

func TestConversationRereadFailureRetriesWithoutReceipt(t *testing.T) {
	bench := docstoretest.Open(t)
	setRow(t, bench, conversationPath, map[string]any{"status": "completed"})
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { calls.Add(1) }))
	defer server.Close()
	service := integrationfanout.Service{Sender: testSender(t, server, 5*time.Second), Receipts: Receipts{Store: bench.Store},
		Conversations: Receipts{Store: bench.Refusing(t, codes.PermissionDenied, tombstonePath)}}
	guard := queuetest.Guarded(t, "owner", "job")
	send := func() (integrationfanout.Report, error) {
		return service.DeliverGuarded(t.Context(), guard, integrationfanout.Event{ConversationID: "conversation", Revision: 1}, []integrationfanout.Target{target("app", server.URL)}, integrationfanout.Budget{})
	}
	r, err := send()
	if err == nil || queue.FromError(err, integrationfanout.CauseInvalid) != queue.Retry(integrationfanout.CauseStore, 0) || calls.Load() != 0 || len(r.Attempts) != 0 || r.Suppressed != 0 {
		t.Fatalf("reread result %+v, %v, sends=%d", r, err, calls.Load())
	}
	service.Conversations = Receipts{Store: bench.Store}
	if r, err = send(); err != nil || len(r.Attempts) != 1 || calls.Load() != 1 {
		t.Fatalf("retry failed: %+v, %v", r, err)
	}
}

func TestConversationSendKeepsClaimSelection(t *testing.T) {
	t.Parallel()
	for name, row := range map[string]map[string]any{
		"merged survivor": {"sync_merged_from": []string{"source"}},
		"folded":          {finalization.FoldedCustodyField: map[string]any{"job_id": "folded", "status": "leased"}},
		"short clip":      {"discarded": true, "finalization_engine": "go", "sync_content_revision": int64(1), finalization.SyncMinimumRevisionField: int64(1), finalization.SyncMinimumDiscardedField: true},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			bench := docstoretest.Open(t)
			setRow(t, bench, conversationPath, row)
			setRow(t, bench, "users/owner/deleted_conversations/source", map[string]any{"sync_merged_into": "conversation"})
			var calls atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { calls.Add(1) }))
			defer server.Close()
			receipts := Receipts{Store: bench.Store}
			service := integrationfanout.Service{Sender: testSender(t, server, 5*time.Second), Receipts: receipts, Conversations: receipts}
			r, err := service.DeliverGuarded(t.Context(), queuetest.Guarded(t, "owner", "job"), integrationfanout.Event{ConversationID: "conversation", Revision: 1}, []integrationfanout.Target{target("app", server.URL), target("", server.URL)}, integrationfanout.Budget{})
			if err != nil || r.Suppressed != 0 || calls.Load() != 2 {
				t.Fatalf("send result %+v, %v, sends=%d", r, err, calls.Load())
			}
		})
	}
}
