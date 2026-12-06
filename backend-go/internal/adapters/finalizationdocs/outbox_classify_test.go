package finalizationdocs

import (
	"context"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// TestBackfillOutboxClassify locks the persistence boundary's error routing.
// A raw cancel passes through so queue.FromError aborts. A CallError whose
// code string is "Canceled" without an unwrapped context sentinel is retried.
func TestBackfillOutboxClassify(t *testing.T) {
	t.Parallel()
	passthrough := []error{nil, queue.ErrLease, context.Canceled, finalization.ErrStale, finalization.ErrFoldedUnbound, fmt.Errorf("read: %w", context.Canceled)}
	for _, err := range passthrough {
		t.Run("passthrough "+fmt.Sprint(err), func(t *testing.T) {
			t.Parallel()
			got := classify(err)
			if err == nil {
				if got != nil {
					t.Fatalf("classify(nil) = %v, want nil", got)
				}
				return
			}
			if !errors.Is(got, err) {
				t.Fatalf("classify() = %v, want %v", got, err)
			}
			if _, ok := errors.AsType[queue.Classified](got); ok {
				t.Fatalf("classify() wrapped passthrough error %v as classified", err)
			}
			if errors.Is(err, context.Canceled) || errors.Is(err, queue.ErrLease) {
				if outcome := queue.FromError(err, "fallback"); outcome != queue.Abort() {
					t.Fatalf("FromError() = %#v, want Abort", outcome)
				}
			}
		})
	}

	cases := []struct {
		name    string
		err     error
		want    queue.Outcome
		unwrap  error
		notWrap error
	}{
		{name: "owner deleting holds the tenant for one minute", err: docstore.ErrOwnerDeleting, want: queue.Hold(CauseDeleting, time.Minute), unwrap: docstore.ErrOwnerDeleting},
		{name: "exists retries unavailable", err: docstore.ErrExists, want: queue.Retry(CauseUnavailable, 0), unwrap: docstore.ErrExists},
		{name: "deadline retries unavailable", err: context.DeadlineExceeded, want: queue.Retry(CauseUnavailable, 0), unwrap: context.DeadlineExceeded},
		{name: "transient call error retries", err: &docstore.CallError{Kind: docstore.KindTransient, Code: "Unavailable"}, want: queue.Retry(CauseUnavailable, 0)},
		{name: "cancel coded as CallError is retried and is not context.Canceled", err: &docstore.CallError{Kind: docstore.KindTransient, Code: "Canceled"}, want: queue.Retry(CauseUnavailable, 0), notWrap: context.Canceled},
		{name: "rejected call error fails", err: &docstore.CallError{Kind: docstore.KindRejected, Code: "InvalidArgument"}, want: queue.Fail(CauseRejected)},
		{name: "zero kind call error fails", err: &docstore.CallError{Code: "Unknown"}, want: queue.Fail(CauseRejected)},
		{name: "plain error fails rejected", err: errors.New("boom"), want: queue.Fail(CauseRejected)},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got := classify(tc.err)
			classified, ok := errors.AsType[queue.Classified](got)
			if !ok {
				t.Fatalf("not classified: %v", got)
			}
			if classified.Outcome() != tc.want {
				t.Fatalf("classify() outcome = %#v, want %#v", classified.Outcome(), tc.want)
			}
			if tc.unwrap != nil && !errors.Is(got, tc.unwrap) {
				t.Fatalf("classify() lost %v", tc.unwrap)
			}
			if tc.notWrap != nil && errors.Is(got, tc.notWrap) {
				t.Fatalf("classify() unexpectedly matched %v", tc.notWrap)
			}
			if outcome := queue.FromError(got, "fallback"); outcome != tc.want {
				t.Fatalf("FromError() = %#v, want %#v", outcome, tc.want)
			}
		})
	}
}
