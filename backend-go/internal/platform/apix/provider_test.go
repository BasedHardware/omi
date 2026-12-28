package apix

import (
	"context"
	"errors"
	"testing"
	"time"
)

func TestProviderCallKeepsDeadlineAndShutdown(t *testing.T) {
	ctx, disconnect := context.WithTimeout(t.Context(), time.Minute)
	defer disconnect()
	var stopped error
	original := newCall(ctx, func() error { return stopped }, Principal{Tenant: "test"}, routeIdentity{}, "", "")
	work, call, cancel := ProviderCall(ctx, original)
	defer cancel()
	deadline, ok := work.Deadline()
	outer, _ := ctx.Deadline()
	if !ok || !deadline.Before(outer) || call.Tenant() != original.Tenant() {
		t.Fatal("missing fixed limit or lost owner")
	}
	disconnect()
	if work.Err() != nil || call.Err() != nil || original.Err() == nil {
		t.Fatal("client cancellation propagated or original call changed")
	}
	stopped = context.Canceled
	if !errors.Is(call.Err(), stopped) {
		t.Fatal("lost shutdown fence")
	}
	earlier, end := context.WithTimeout(t.Context(), time.Second)
	defer end()
	bounded, live, stop := ProviderCall(earlier, newCall(earlier, nil, Principal{}, routeIdentity{}, "", ""))
	defer stop()
	got, _ := bounded.Deadline()
	want, _ := earlier.Deadline()
	if !got.Equal(want) {
		t.Fatal("extended original deadline")
	}
	stop()
	if !errors.Is(live.Err(), context.Canceled) {
		t.Fatal("commit allowed after limit")
	}
}
