package finalization

import (
	"context"
	"errors"
	"sync/atomic"
	"testing"

	"github.com/jackc/pgx/v5"

	"github.com/BasedHardware/omi/backend-go/internal/finalization/rules"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

type failingExpiry struct {
	FoldedAdmission
	calls atomic.Int32
}

func (f *failingExpiry) ExpireFoldedSync(context.Context, queue.Guarded, Intent) (bool, error) {
	f.calls.Add(1)
	return false, errors.New("fixture store refuses the expiry")
}

// unboundWork exhausts a job whose admission never bound it.
type unboundWork struct{ *Service }

func (unboundWork) Work(context.Context, *queue.Run) queue.Outcome { return queue.Retry(CauseStore, 0) }

func TestRepeatedFoldedExpiryFailuresParkAtTheReconcileCap(t *testing.T) {
	t.Parallel()
	kind := Declaration()
	kind.Formats = append(kind.Formats, FoldedSyncFormat)
	policy := queuetest.Policy()
	policy.MaxAttempts = 1
	h := queuetest.Open(t, policy, kind)
	conn, err := pgx.Connect(t.Context(), h.URL)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := conn.Close(context.Background()); closeErr != nil {
			t.Error(closeErr)
		}
	})
	folded := &failingExpiry{}
	service := &Service{Queue: h.Store, Folded: folded}
	ref := Ref{"owner", "conversation"}
	intent := Intent{Ref: ref, JobID: JobID(ref, 1), Trigger: rules.SyncUpdate, OwnerEpoch: 2, Revision: 1, SourceRevision: 1}
	if _, err := service.StageFoldedSync(t.Context(), intent); err != nil {
		t.Fatal(err)
	}
	h.Start(map[string]queue.Handler{Kind: unboundWork{service}})
	for tries := 1; tries < policy.ReconcileMax; tries++ {
		h.Until(intent.JobID, "the failed expiry is counted", func(j queue.Job) bool {
			return j.State == queue.StateWaiting && j.ReconcileAttempts == tries
		})
		// Skip the outage floor instead of waiting it out.
		if _, err := conn.Exec(t.Context(), "UPDATE queue_jobs SET ready_at=clock_timestamp() WHERE job_key=$1", intent.JobID); err != nil {
			t.Fatal(err)
		}
	}
	job := settled(t, h, intent, queue.TerminalFailure)
	if job.State != queue.StateParked || job.Reason == nil || *job.Reason != queue.CauseReconcileExhausted || !job.Initializing {
		t.Fatalf("job = %+v, want the initialization parked for repair", job)
	}
	if got := int(folded.calls.Load()); got != policy.ReconcileMax {
		t.Fatalf("expiry ran %d times, want %d", got, policy.ReconcileMax)
	}
}
