package main

import (
	"context"
	"errors"
	"fmt"
	"testing"

	"github.com/jackc/pgx/v5/pgconn"
)

func TestErrorClassNamesTypeNotMessage(t *testing.T) {
	for _, tc := range []struct {
		err  error
		want string
	}{
		{fmt.Errorf("uid secret: %w", context.DeadlineExceeded), "context.deadlineExceededError"},
		{fmt.Errorf("uid secret: %w", &pgconn.PgError{Code: "57014", Message: "uid secret"}), "*pgconn.PgError/57014"},
		{errors.New("uid secret"), "*errors.errorString"},
		{errors.Join(fmt.Errorf("uid secret: %w", context.DeadlineExceeded), errors.New("other")), "context.deadlineExceededError"},
		{errors.Join(errors.New("first"), &pgconn.PgError{Code: "40001", Message: "uid secret"}), "*pgconn.PgError/40001"},
		{fmt.Errorf("wrap: %w", errors.Join(errors.New("leaf"))), "*errors.errorString"},
	} {
		if got := errorClass(tc.err); got != tc.want {
			t.Fatalf("errorClass = %q, want %q", got, tc.want)
		}
	}
}
