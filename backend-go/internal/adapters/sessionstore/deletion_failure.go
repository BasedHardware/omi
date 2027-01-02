package sessionstore

import (
	"context"
	"errors"
	"net"

	"github.com/jackc/pgx/v5/pgconn"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// DeletionFailureReasons lists the bounded metric labels for unavailable checks.
func DeletionFailureReasons() []string {
	return []string{"postgres_wait", "postgres_query_timeout", "firestore_timeout",
		"conflict", "network", "permission", "unavailable", "upstream_deadline",
		"firestore_error", "other"}
}

// Only count the shared budget when its own context expired. An RPC can
// return DeadlineExceeded earlier, and a caller can have a shorter deadline.
func deletionFailure(parent, check context.Context, phase string, err error) string {
	if parent.Err() != nil {
		return "other"
	}
	if errors.Is(check.Err(), context.DeadlineExceeded) {
		return phase
	}
	if errors.Is(err, context.Canceled) {
		return "other"
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return "upstream_deadline"
	}
	if call, ok := errors.AsType[*docstore.CallError](err); ok {
		switch call.Code {
		case "Aborted":
			return "conflict"
		case "PermissionDenied", "Unauthenticated":
			return "permission"
		case "Unavailable":
			return "unavailable"
		case "DeadlineExceeded":
			return "upstream_deadline"
		}
	}
	if db, ok := errors.AsType[*pgconn.PgError](err); ok {
		switch db.Code {
		case "40001", "40P01":
			return "conflict"
		case "42501", "28000", "28P01":
			return "permission"
		}
	}
	var op *net.OpError
	var dns *net.DNSError
	if errors.As(err, &op) || errors.As(err, &dns) {
		return "network"
	}
	if phase == "firestore_timeout" {
		return "firestore_error"
	}
	return "other"
}
