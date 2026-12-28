package omidevice

import (
	"context"
	"errors"
	"testing"
	"time"
)

func TestWaitDisconnectReportsLostLink(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	polls := 0
	err := waitDisconnect(ctx, time.Millisecond, func() (bool, error) {
		polls++
		return polls < 3, nil
	})
	if !errors.Is(err, ErrDisconnected) {
		t.Fatalf("want ErrDisconnected, got %v", err)
	}
	if polls != 3 {
		t.Fatalf("want 3 polls, got %d", polls)
	}
}

func TestWaitDisconnectKeepsPollingAfterCheckError(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	polls := 0
	err := waitDisconnect(ctx, time.Millisecond, func() (bool, error) {
		polls++
		if polls == 3 {
			cancel()
		}
		return false, errors.New("no reply")
	})
	if !errors.Is(err, context.Canceled) {
		t.Fatalf("want context.Canceled, got %v", err)
	}
	if polls < 3 {
		t.Fatalf("want polling to go on after an error, got %d polls", polls)
	}
}

func TestWaitDisconnectReturnsContextErrorWhileConnected(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer cancel()

	err := waitDisconnect(ctx, time.Millisecond, func() (bool, error) { return true, nil })
	if !errors.Is(err, context.DeadlineExceeded) || errors.Is(err, ErrDisconnected) {
		t.Fatalf("want context.DeadlineExceeded, got %v", err)
	}
}
