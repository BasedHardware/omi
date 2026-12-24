package listenbatch

import (
	"context"
	"errors"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestBatchEpochOverlapCancellationAndFailure(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	key := redistest.Unique(t, "owner") + ":record"
	pending := "listen:conv_epoch_pending:" + key
	check := func(want int64) {
		t.Helper()
		result, err := client.Do(t.Context(), "SCARD", pending)
		if err != nil || result.Int != want {
			t.Fatalf("SCARD %+v %v, want %d", result, err, want)
		}
	}
	missed := func() { t.Error("missed epoch") }
	sentinel := errors.New("commit failed")
	err := bracket(t.Context(), client, key, missed, func() error {
		check(1)
		ctx, cancel := context.WithCancel(t.Context())
		defer cancel()
		failed := bracket(ctx, client, key, missed, func() error { check(2); cancel(); return sentinel })
		check(1)
		return failed
	})
	if !errors.Is(err, sentinel) {
		t.Fatal(err)
	}
	check(0)
}
