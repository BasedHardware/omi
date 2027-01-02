//go:build !ble

package omidevice

import (
	"context"
	"errors"
	"testing"
	"time"
)

func TestScanListenDisabledWithoutBLETag(t *testing.T) {
	// Default build (!ble) must not touch the adapter.
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()

	if _, err := Scan(ctx, 100*time.Millisecond); !errors.Is(err, ErrBLEDisabled) {
		t.Fatalf("Scan: want ErrBLEDisabled, got %v", err)
	}
	if err := Listen(ctx, "aa:bb:cc:dd:ee:ff", func([]byte) {}); !errors.Is(err, ErrBLEDisabled) {
		t.Fatalf("Listen: want ErrBLEDisabled, got %v", err)
	}
	if err := ListenPayload(ctx, "aa:bb:cc:dd:ee:ff", func([]byte) {}); !errors.Is(err, ErrBLEDisabled) {
		t.Fatalf("ListenPayload: want ErrBLEDisabled, got %v", err)
	}
	if _, err := ReadCodec(ctx, "aa:bb:cc:dd:ee:ff"); !errors.Is(err, ErrBLEDisabled) {
		t.Fatalf("ReadCodec: want ErrBLEDisabled, got %v", err)
	}
}

func TestConnectDecision(t *testing.T) {
	cancelled, cancel := context.WithCancel(context.Background())
	cancel()
	for _, tc := range []struct {
		name         string
		ctx          context.Context
		found        bool
		wantFallback bool
		wantErr      error
	}{
		{"cancelled and found", cancelled, true, false, context.Canceled},
		{"cancelled and not found", cancelled, false, false, context.Canceled},
		{"live and not found", context.Background(), false, true, nil},
		{"live and found", context.Background(), true, false, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			fallback, err := connectDecision(tc.ctx, tc.found)
			if fallback != tc.wantFallback || !errors.Is(err, tc.wantErr) {
				t.Fatalf("connectDecision = (%v, %v), want (%v, %v)", fallback, err, tc.wantFallback, tc.wantErr)
			}
		})
	}
}

func TestJoinScanRetriesStopUntilScanReturns(t *testing.T) {
	done := make(chan error, 1)
	stops := 0
	// The first request is rejected, as when the scan has not started yet.
	stop := func() {
		if stops++; stops == 2 {
			done <- nil
		}
	}
	if !joinScan(stop, done, 5*time.Second) {
		t.Fatal("joinScan gave up on a scan that stopped")
	}
	if stops < 2 {
		t.Fatalf("stop called %d times, want a retry", stops)
	}
}

func TestJoinScanReportsStuckScan(t *testing.T) {
	if joinScan(func() {}, make(chan error), 20*time.Millisecond) {
		t.Fatal("joinScan reported a running scan as stopped")
	}
}
