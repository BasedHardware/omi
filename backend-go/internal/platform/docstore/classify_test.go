package docstore

import (
	"context"
	"errors"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

func TestClassifyPreservesContextCancelAndDeadline(t *testing.T) {
	for _, test := range []struct {
		name string
		err  error
	}{
		{name: "canceled", err: context.Canceled},
		{name: "deadline exceeded", err: context.DeadlineExceeded},
	} {
		t.Run(test.name, func(t *testing.T) {
			err := classify(test.err)
			if !errors.Is(err, test.err) {
				t.Fatalf("classify(%v) = %v, want the context error unchanged", test.err, err)
			}
			if _, ok := errors.AsType[*CallError](err); ok {
				t.Fatalf("classify(%v) = %v, want no CallError", test.err, err)
			}
		})
	}
}

func TestClassifyStatusCancelUnwrapsToContext(t *testing.T) {
	err := classify(status.Error(codes.Canceled, "document contents must not leak"))
	var got *CallError
	if !errors.As(err, &got) || got.Kind != KindTransient || got.Code != codes.Canceled.String() {
		t.Fatalf("status cancel = %v, want transient CallError", err)
	}
	if !errors.Is(err, context.Canceled) {
		t.Fatal("status cancel does not unwrap to context.Canceled")
	}
	if errors.Is(err, context.DeadlineExceeded) {
		t.Fatal("status cancel matched deadline")
	}
	deadline := classify(status.Error(codes.DeadlineExceeded, "slow"))
	if !errors.Is(deadline, context.DeadlineExceeded) {
		t.Fatal("status deadline does not unwrap")
	}
}

func TestClassifyUnavailableStaysTransientCallError(t *testing.T) {
	err := classify(status.Error(codes.Unavailable, "try again"))
	var got *CallError
	if !errors.As(err, &got) || got.Kind != KindTransient || got.Code != codes.Unavailable.String() {
		t.Fatalf("unavailable = %v", err)
	}
	if errors.Is(err, context.Canceled) || errors.Is(err, context.DeadlineExceeded) {
		t.Fatal("unavailable looked like a context error")
	}
	if got.Error() != "docstore: Unavailable" {
		t.Fatalf("Error() = %q", got.Error())
	}
}

func TestClassifyMarkerNotFoundAsRejected(t *testing.T) {
	err := classifyMarkerRead(status.Error(codes.NotFound, "database not found"))
	var got *CallError
	if !errors.As(err, &got) || got.Kind != KindRejected || got.Code != codes.NotFound.String() || errors.Is(err, ErrMissing) {
		t.Fatalf("classify marker NotFound = %v, want rejected NotFound distinct from ErrMissing", err)
	}
}

func TestOpenRefusesNonLoopbackEmulator(t *testing.T) {
	if _, err := Open(context.Background(), Config{Project: "demo", Emulator: "example.com:8080"}); err == nil {
		t.Fatal("public emulator host was accepted")
	}
	if _, err := Open(context.Background(), Config{Project: "demo", Emulator: "localhost:8080"}); err == nil {
		t.Fatal("localhost is not a literal loopback IP")
	}
}
