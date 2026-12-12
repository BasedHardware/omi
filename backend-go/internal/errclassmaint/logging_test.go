package errclassmaint

import (
	"context"
	"encoding/json"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

func TestLoggingBudget(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		pages   []logPage
		examine int
		n       int
		stop    Stop
	}{
		{"exact-finished", []logPage{{Entries: make([]Entry, 2)}}, 2, 2, ""},
		{"entry-bound", []logPage{{Entries: make([]Entry, 2), NextToken: "next"}}, 2, 2, StopEntries},
		{"oversize-response", []logPage{{Entries: make([]Entry, 3)}}, 2, 2, StopEntries},
		{"empty-pages-count", []logPage{{NextToken: "next"}, {NextToken: "later"}}, 2, 0, StopPages},
		{"continue-token", []logPage{{Entries: make([]Entry, 1), NextToken: "next"}, {Entries: make([]Entry, 1)}}, 3, 2, ""},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			i := 0
			r, err := NewLoggingReader("test", func(ctx context.Context, _ queue.Guarded, body []byte) (int, []byte, error) {
				if _, ok := ctx.Deadline(); !ok {
					return 0, nil, errors.New("logging request had no deadline")
				}
				if i >= len(tc.pages) {
					t.Error("page cap exceeded")
					return 0, nil, errors.New("unexpected logging page")
				}
				var request logRequest
				if err := json.Unmarshal(body, &request); err != nil {
					return 0, nil, err
				}
				if i > 0 && request.PageToken != tc.pages[i-1].NextToken {
					t.Errorf("page token %q, want %q", request.PageToken, tc.pages[i-1].NextToken)
				}
				raw, err := json.Marshal(tc.pages[i])
				i++
				return 200, raw, err
			})
			if err != nil {
				t.Fatal(err)
			}
			got, readErr := r.Read(t.Context(), queuetest.Guarded(t, Tenant, Kind),
				Query{Pass: MainPass, Limit: 2, Examine: tc.examine, Pages: len(tc.pages)})
			if readErr != nil {
				t.Fatal(readErr)
			}
			if len(got.Entries) != tc.n || got.Stop != tc.stop || i != len(tc.pages) {
				t.Fatalf("entries=%d stop=%q requests=%d", len(got.Entries), got.Stop, i)
			}
		})
	}
}

func TestTruncatedReadNeverOpensBaseline(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 10, 21, 30, 0, 0, time.UTC)
	store := &baselineStub{}
	logs := logStub(func(_ context.Context, _ queue.Guarded, q Query) LogRead {
		if q.Pass == WarningPass {
			return LogRead{Entries: make([]Entry, 20), Stop: StopPages}
		}
		return LogRead{}
	})
	svc, h := newService(t, logs, store, now, DefaultConfig())
	h.Start(map[string]queue.Handler{Kind: svc})
	job, err := svc.Admit(t.Context(), now)
	if err != nil {
		t.Fatal(err)
	}
	receipt := getReceipt(t, h.Settled(job.Key))
	if receipt.Outcome != SweepTruncated || receipt.LogEntries != 20 || receipt.Passes[WarningPass] !=
		(PassReceipt{Examined: 20, Stop: StopPages}) || store.loads.Load() != 0 || store.saves.Load() != 0 {
		t.Fatalf("truncated tick receipt=%+v loads=%d saves=%d", receipt, store.loads.Load(), store.saves.Load())
	}
}

func TestLoggingUnderfilledPages(t *testing.T) {
	t.Parallel()
	cfg := DefaultConfig()
	calls := 0
	reader, err := NewLoggingReader("test", func(_ context.Context, _ queue.Guarded, body []byte) (int, []byte, error) {
		var request logRequest
		if err := json.Unmarshal(body, &request); err != nil {
			return 0, nil, err
		}
		calls++
		page := logPage{Entries: make([]Entry, min(request.PageSize, cfg.Limit-1))}
		if request.PageSize == cfg.Limit {
			page.NextToken = "more"
		}
		raw, err := json.Marshal(page)
		return 200, raw, err
	})
	if err != nil {
		t.Fatal(err)
	}
	got, err := reader.Read(t.Context(), queue.GuardedForTest(t, Tenant, Kind), Query{
		Pass: MainPass, Limit: cfg.Limit, Examine: cfg.Examine, Pages: cfg.pages(),
	})
	if err != nil || got.Stop != "" || len(got.Entries) != cfg.Examine || calls != 61 {
		t.Fatalf("entries=%d calls=%d stop=%q err=%v", len(got.Entries), calls, got.Stop, err)
	}
}
