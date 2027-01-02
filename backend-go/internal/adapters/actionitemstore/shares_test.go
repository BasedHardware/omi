package actionitemstore_test

import (
	"errors"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/actionitemstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

// The error reaches the user as "try again", so the next accept must be able to win.
func TestAnAcceptThatNeverLearnedItsOutcomeCanBeRetried(t *testing.T) {
	b := open(t)
	client, lost := redistest.LossyTimes(t, os.Getenv, "SADD", 2)
	store := actionitemstore.New(b.docs.Store, client, b.queue.Store, clock.Fixed{T: b.now}, actionitemstore.Config{})
	if first, err := store.AcceptShare(t.Context(), b.call, b.uid); !errors.Is(err, actionitemstore.ErrShareUnavailable) || first || lost() != 2 {
		t.Fatalf("accept = %t, %v after %d lost replies", first, err, lost())
	}
	for _, want := range []bool{true, false} {
		if first, err := store.AcceptShare(t.Context(), b.call, b.uid); err != nil || first != want {
			t.Fatalf("accept = %t, %v; want %t", first, err, want)
		}
	}
}
