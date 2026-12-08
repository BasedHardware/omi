package finalization

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestStatusUsesQueueAttemptsAndDispositions(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		state   queue.State
		result  *queue.Terminal
		attempt int
		want    JobStatus
	}{
		{queue.StateReady, nil, 0, JobStatus{Status: "queued", TerminalOutcome: "unknown"}},
		{queue.StateWaiting, nil, 2, JobStatus{Status: "queued", AttemptCount: 2, TerminalOutcome: "unknown"}},
		{queue.StateLeased, nil, 3, JobStatus{Status: "leased", AttemptCount: 2, TerminalOutcome: "unknown"}},
		{queue.StateParked, new(queue.TerminalFailure), 3, JobStatus{Status: "dead_letter", AttemptCount: 3, TerminalOutcome: "failure"}},
		{queue.StateCompleted, new(queue.TerminalSuccess), 3, JobStatus{Status: "completed", AttemptCount: 2, TerminalOutcome: "success"}},
		{queue.StateCompleted, new(queue.TerminalFenced), 3, JobStatus{Status: "completed", AttemptCount: 2, TerminalOutcome: "stale"}},
	} {
		status, err := projectJobStatus(queue.Job{State: tc.state, Attempts: tc.attempt, Outcome: tc.result})
		if err != nil || status != tc.want {
			t.Errorf("%s status = %+v, %v; want %+v", tc.state, status, err, tc.want)
		}
	}
}
