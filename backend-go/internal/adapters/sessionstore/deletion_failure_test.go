package sessionstore

import (
	"context"
	"errors"
	"net"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestDeletionFailureCodes(t *testing.T) {
	live := t.Context()
	expired, cancel := context.WithDeadline(live, time.Now().Add(-time.Second))
	defer cancel()
	for _, tc := range []struct {
		err  error
		want string
	}{
		{&pgconn.PgError{Code: "40P01"}, "conflict"},
		{&pgconn.PgError{Code: "40001"}, "conflict"},
		{&pgconn.PgError{Code: "42501"}, "permission"},
		{&docstore.CallError{Code: "Unauthenticated"}, "permission"},
		{&docstore.CallError{Code: "ResourceExhausted"}, "firestore_error"},
		{&net.DNSError{}, "network"},
		{errors.New("PermissionDenied"), "firestore_error"},
	} {
		if got := deletionFailure(live, live, "firestore_timeout", errors.Join(tc.err)); got != tc.want {
			t.Errorf("%T: %s, want %s", tc.err, got, tc.want)
		}
	}
	if got := deletionFailure(expired, expired, "postgres_wait", context.DeadlineExceeded); got != "other" {
		t.Fatal(got)
	}
	if got := deletionFailure(live, live, "postgres_query_timeout", errors.New("failed query")); got != "other" {
		t.Fatal(got)
	}
}
