package main

import (
	"context"
	"errors"
	"fmt"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/prometheus/client_golang/prometheus"
	dto "github.com/prometheus/client_model/go"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionFailureCause(t *testing.T) {
	t.Parallel()
	for err, want := range map[error]string{
		errors.New("private remote text"):                                    "unknown",
		&pgconn.PgError{Code: "42501", Message: "private SQL"}:               "permission_denied",
		context.DeadlineExceeded:                                             "timeout",
		session.ErrRetained:                                                  "retained",
		session.ErrInitializeRefused:                                         "first_publish_refused",
		session.ErrInitializeAbsent:                                          "conversation_unconfirmed",
		errors.Join(session.ErrMissingBinding, session.ErrInitializeRefused): "first_publish_refused",
		batchobjects.ErrStagingDelete:                                        "staging_delete",
		batchobjects.ErrStagingChunk:                                         "invalid_staging_key",
		&docstore.DocumentSizeError{}:                                        "size",
		// docstore marks a field over the value limit on its rejected call.
		fmt.Errorf("%w %w", &docstore.CallError{Kind: docstore.KindRejected, Code: "InvalidArgument"}, docstore.ErrFieldSize): "size",
		&docstore.CallError{Kind: docstore.KindRejected, Code: "InvalidArgument"}:                                             "rejected",
	} {
		if got := sessionFailureCause(fmt.Errorf("private context: %w", err)); got != want {
			t.Errorf("got %q want %q", got, want)
		}
	}
}

func checkSessionFailures(t *testing.T, counter prometheus.Counter, want float64) {
	t.Helper()
	var m dto.Metric
	if err := counter.Write(&m); err != nil {
		t.Fatal(err)
	}
	if got := m.GetCounter().GetValue(); got != want {
		t.Fatalf("failure count %v want %v", got, want)
	}
}
