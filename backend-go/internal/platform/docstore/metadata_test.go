package docstore

import (
	"errors"
	"strings"
	"testing"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

func TestNamedSizeRejectionPreservesOnlyBoundedIdentity(t *testing.T) {
	t.Parallel()
	ref, err := Doc("users", "owner", "conversations", "example")
	if err != nil {
		t.Fatal(err)
	}
	cause := classify(status.Error(codes.InvalidArgument, "Document 'projects/example/databases/(default)/documents/users/owner/conversations/example' cannot be written because its size exceeds the maximum allowed size"))
	limit, ok := errors.AsType[*DocumentSizeError](cause)
	if !ok || !limit.Named() || !limit.Names(ref) || strings.Contains(cause.Error(), "owner") {
		t.Fatalf("incorrect size classification: %v", cause)
	}
}

func TestFieldSizeRejectionStaysRejectedAndIsMarked(t *testing.T) {
	t.Parallel()
	cause := classify(status.Error(codes.InvalidArgument, `The value of property "transcript_segments" is longer than 1048487 bytes.`))
	call, ok := errors.AsType[*CallError](cause)
	if !ok || call.Kind != KindRejected || call.Code != "InvalidArgument" || !errors.Is(cause, ErrFieldSize) || strings.Contains(cause.Error(), "transcript") {
		t.Fatalf("incorrect field size classification: %v", cause)
	}
	if other := classify(status.Error(codes.InvalidArgument, "some other argument")); errors.Is(other, ErrFieldSize) {
		t.Fatalf("an unrelated rejection was marked as a size rejection: %v", other)
	}
}
