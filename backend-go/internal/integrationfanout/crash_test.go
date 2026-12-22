package integrationfanout

import (
	"context"
	"net/http"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type crashFanout struct {
	bench      docstoretest.Bench
	afterWrite bool
	claims     chan claimTrace
}

type claimTrace struct {
	sends   []Delivery
	records []Attempt
	report  Report
}

func (f crashFanout) Work(ctx context.Context, run *queue.Run) queue.Outcome {
	// Only Firestore state survives the panic. The trace goes to the test, never to the next claim.
	c := &fanoutClaim{crashFanout: f}
	defer func() { f.claims <- c.trace }()
	service := Service{Sender: c, Receipts: c}
	var targets []Target
	for _, app := range []string{"market", "", "tail"} {
		targets = append(targets, Target{AppID: app, Enabled: true, Created: true, URL: "https://example.invalid"})
	}
	var err error
	c.trace.report, err = service.Deliver(ctx, run, Event{ConversationID: "conversation", Revision: 1}, targets)
	if err != nil {
		return queue.FromError(err, CauseStore)
	}
	if c.trace.report.Dropped {
		return queue.DoneWith(CauseDropped)
	}
	return queue.Done()
}

func (crashFanout) Exhausted(context.Context, *queue.Reconcile) queue.Resolution { return queue.Park() }

type fanoutClaim struct {
	crashFanout
	trace claimTrace
}

func (c *fanoutClaim) Send(_ context.Context, _ queue.Guarded, d Delivery) (Result, error) {
	c.trace.sends = append(c.trace.sends, d)
	if d.AppID == "" {
		return Result{Disposition: Rejected, Status: http.StatusBadRequest, Failure: HTTPFailure}, nil
	}
	return Result{Disposition: Accepted, Status: http.StatusOK, Message: d.AppID}, nil
}

// One isolated emulator project per cut, with a single owner and revision.
func (c *fanoutClaim) Read(ctx context.Context, _ queue.Guarded, _ Event, _ []Receipt) (map[Receipt]Settlement, error) {
	docs, err := c.bench.Raw.Collection("attempts").Documents(ctx).GetAll()
	if err != nil {
		return nil, err
	}
	settled := make(map[Receipt]Settlement)
	for _, doc := range docs {
		var a Attempt
		if err := doc.DataTo(&a); err != nil {
			return nil, err
		}
		settled[a.Receipt] = Settlement{Disposition: a.Disposition, Pending: &a}
	}
	return settled, nil
}

func (c *fanoutClaim) Record(ctx context.Context, _ queue.Guarded, a Attempt) error {
	c.trace.records = append(c.trace.records, a)
	cut := a.Number == 1 && a.AppID == ""
	if cut && !c.afterWrite {
		panic("developer responded before receipt commit")
	}
	_, err := c.bench.Raw.Collection("attempts").Doc("target-"+a.AppID).Create(ctx, a)
	if err == nil && cut {
		panic("developer receipt committed before next send")
	}
	return err
}

func (*fanoutClaim) Bookkeep(context.Context, queue.Guarded, Attempt) error {
	panic("bookkeeping belongs to the caller after Deliver")
}

func TestFanoutCrashAtDeveloperReceipt(t *testing.T) {
	t.Parallel()
	for _, cut := range []struct {
		name       string
		afterWrite bool
		recovered  int
	}{
		{"before_commit", false, 1},
		{"after_commit", true, 2},
	} {
		t.Run(cut.name, func(t *testing.T) {
			t.Parallel()
			f := crashFanout{bench: docstoretest.Open(t), afterWrite: cut.afterWrite, claims: make(chan claimTrace, queuetest.Policy().MaxAttempts)}
			h := queuetest.Open(t, queuetest.Policy(), queue.Kind{
				Name: "fanout", Formats: []int{1}, Steps: []string{"send"}, Causes: Causes(),
			})
			h.Start(map[string]queue.Handler{"fanout": f})
			if _, err := h.Store.Enqueue(t.Context(), queue.NewJob{
				Key: "job", Tenant: "owner", Kind: "fanout", Format: 1, Step: "send", Subject: "conversation",
			}); err != nil {
				t.Fatal(err)
			}
			job := h.Settled("job")
			if job.State != queue.StateCompleted || job.Attempts != 2 || job.Reason == nil || *job.Reason != CauseDropped {
				t.Fatalf("job=%+v reports=%v", job, h.Reports())
			}
			first, next := <-f.claims, <-f.claims
			if len(first.sends) != 2 || len(first.records) != 2 ||
				first.records[0].AppID != "market" || !first.records[0].RecordUsage ||
				first.records[1].AppID != "" || !first.records[1].DeadLetter {
				t.Fatalf("unexpected partial fanout: %+v", first)
			}
			if len(next.report.Recovered) != cut.recovered || !next.report.Dropped {
				t.Fatalf("recovery: %+v", next.report)
			}
			for _, a := range first.records[:cut.recovered] {
				if !slices.Contains(next.report.Recovered, a) {
					t.Fatalf("lost original attempt %+v in %+v", a, next.report)
				}
			}
			want := []string{"market", "", "tail"}[cut.recovered:]
			if len(next.sends) != len(want) || len(next.report.Attempts) != len(want) || !slices.Equal(next.records, next.report.Attempts) {
				t.Fatalf("expected sends %q, got %+v", want, next)
			}
			for i, app := range want {
				d, a := next.sends[i], next.report.Attempts[i]
				if d.AppID != app || a.AppID != app || d.IdempotencyKey != queue.OperationID("job", "integration:"+app) ||
					a.Number != 2 || a.ClaimToken == first.records[0].ClaimToken || a.DeadLetter != (app == "") || a.RecordUsage != (app != "") {
					t.Fatalf("unexpected retry for %q: %+v %+v", app, d, a)
				}
			}
			if !cut.afterWrite && first.sends[1].IdempotencyKey != next.sends[0].IdempotencyKey {
				t.Fatal("unrecorded delivery changed identity on retry")
			}
		})
	}
}
