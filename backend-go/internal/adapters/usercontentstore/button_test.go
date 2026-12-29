package usercontentstore_test

import (
	"context"
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type deliveryFunc func(context.Context, string, string, usercontent.ButtonEvent) error

func (f deliveryFunc) DeliverButton(ctx context.Context, owner, target string, event usercontent.ButtonEvent) error {
	return f(ctx, owner, target, event)
}

func TestButtonEventChecksOptInAndAcknowledgesDeliveryOutcomes(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	const target = "https://public.example.test/event?credential=synthetic-callback-secret"
	var deliveryResult error
	deliveries := 0
	store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{
		Delivery: deliveryFunc(func(_ context.Context, owner, raw string, event usercontent.ButtonEvent) error {
			deliveries++
			if owner != b.owner || raw != target || event.EventID != "248396fc-2c80-413b-a6f8-ed4693cc1295" ||
				event.Gesture != "double_tap" || event.DeviceID != "device" || event.Timestamp != "2026-01-02T03:04:05+00:00" ||
				event.SessionID == nil || *event.SessionID != "demo-session" {
				t.Errorf("delivery received the wrong authenticated owner, URL or gesture: %+v", event)
			}
			return deliveryResult
		}),
	})
	kit := mountEmulatorSliceB(t, b, store)
	const path = "/v1/users/developer/button-event"
	const body = `{"button_event":"double_tap","device_id":"device","event_id":"248396fc-2c80-413b-a6f8-ed4693cc1295","timestamp":1767323045000,"session_id":"demo-session"}`
	urlKey := "users:" + b.owner + ":developer:webhook:WebhookType.button_event"
	toggleKey := "users:" + b.owner + ":developer:webhook_status:WebhookType.button_event"

	checkAccepted := func(wantDeliveries int) {
		t.Helper()
		got := emulatorRequest(t, kit, http.MethodPost, path, body, b.owner)
		if got.Code != 200 || strings.TrimSpace(got.Body.String()) != `{"message":null,"status":"ok"}` || deliveries != wantDeliveries {
			t.Fatalf("button receipt got %d %s, delivery calls %d want %d", got.Code, got.Body, deliveries, wantDeliveries)
		}
	}
	checkAccepted(0) // absent toggle
	b.setRedis(t, toggleKey, "true")
	checkAccepted(0) // enabled without a URL
	b.setRedis(t, urlKey, target)
	b.setRedis(t, toggleKey, "false")
	checkAccepted(0)
	b.setRedis(t, toggleKey, "true")
	for i, outcome := range []error{nil, errors.New("deterministic refusal"), errors.New("redirect"), errors.New("attempts exhausted")} {
		deliveryResult = outcome
		checkAccepted(i + 1)
	}
	apitest.ScanLogs(t, kit.Logs(), b.owner, "synthetic-callback-secret", "demo-session")
	missingDelivery := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{})
	got := emulatorRequest(t, mountEmulatorSliceB(t, b, missingDelivery), http.MethodPost, path, body, b.owner)
	if got.Code != 503 {
		t.Fatalf("configured delivery with no staging port got %d %s", got.Code, got.Body)
	}
}

func TestButtonEventSerializesDeviceAndRechecksMarkerAfterWaiting(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	b.setRedis(t, "users:"+b.owner+":developer:webhook_status:WebhookType.button_event", "true")
	b.setRedis(t, "users:"+b.owner+":developer:webhook:WebhookType.button_event", "https://public.example.test")
	entered := make(chan string, 3)
	releaseFirst := make(chan struct{})
	store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{
		Delivery: deliveryFunc(func(ctx context.Context, _, _ string, event usercontent.ButtonEvent) error {
			entered <- event.EventID
			if event.EventID == "first" {
				select {
				case <-releaseFirst:
				case <-ctx.Done():
					return ctx.Err()
				}
			}
			return nil
		}),
	})
	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()
	call := apitest.CallForTest(t, b.owner)
	finishFirst := make(chan error, 1)
	go func() {
		finishFirst <- store.ButtonEvent(ctx, call, usercontent.ButtonEvent{DeviceID: "device", EventID: "first"})
	}()
	if got := nextDelivery(t, ctx, entered); got != "first" {
		t.Fatalf("unexpected first delivery %q", got)
	}

	finishSecond := make(chan error, 1)
	go func() {
		finishSecond <- store.ButtonEvent(ctx, call, usercontent.ButtonEvent{DeviceID: "device", EventID: "second"})
	}()
	if err := store.ButtonEvent(ctx, call, usercontent.ButtonEvent{DeviceID: "other-device", EventID: "other"}); err != nil {
		t.Fatal(err)
	}
	if got := nextDelivery(t, ctx, entered); got != "other" {
		t.Fatalf("same-device event overtook the blocked delivery: %q", got)
	}
	b.docs.Mark(t, b.owner, map[string]any{"wipe_status": "in_progress"})
	close(releaseFirst)
	select {
	case err := <-finishFirst:
		if err != nil {
			t.Fatal(err)
		}
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case err := <-finishSecond:
		if !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Fatalf("waiting gesture was admitted during deletion: %v", err)
		}
	case <-ctx.Done():
		t.Fatal(ctx.Err())
	}
	select {
	case got := <-entered:
		t.Fatalf("a waiting gesture reached delivery: %q", got)
	default:
	}
}

func nextDelivery(t *testing.T, ctx context.Context, events <-chan string) string {
	t.Helper()
	select {
	case event := <-events:
		return event
	case <-ctx.Done():
		t.Fatal(ctx.Err())
		return ""
	}
}
