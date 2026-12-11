package usercontentstore_test

import (
	"context"
	"errors"
	"maps"
	"net"
	"net/http"
	"net/netip"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usercontent"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

type resolverFunc func(context.Context, string, string) ([]netip.Addr, error)

func (f resolverFunc) LookupNetIP(ctx context.Context, network, host string) ([]netip.Addr, error) {
	return f(ctx, network, host)
}

func publicDNS(context.Context, string, string) ([]netip.Addr, error) {
	return []netip.Addr{netip.MustParseAddr("8.8.8.8"), netip.MustParseAddr("2606:4700:4700::1111")}, nil
}

func TestWebhookRedisBytesForAllPythonEnumMembers(t *testing.T) {
	t.Parallel()
	vectors := []struct {
		kind          usercontent.WebhookType
		urlKey        string
		toggleKey     string
		healthKey     string
		settingSuffix string
	}{
		{usercontent.AudioBytes, "users:{uid}:developer:webhook:WebhookType.audio_bytes", "users:{uid}:developer:webhook_status:WebhookType.audio_bytes", "dev_webhook_health:{uid}:audio_bytes", ",5"},
		{usercontent.AudioBytesWebsocket, "users:{uid}:developer:webhook:WebhookType.audio_bytes_websocket", "users:{uid}:developer:webhook_status:WebhookType.audio_bytes_websocket", "dev_webhook_health:{uid}:audio_bytes_websocket", ""},
		{usercontent.RealtimeTranscript, "users:{uid}:developer:webhook:WebhookType.realtime_transcript", "users:{uid}:developer:webhook_status:WebhookType.realtime_transcript", "dev_webhook_health:{uid}:realtime_transcript", ""},
		{usercontent.MemoryCreated, "users:{uid}:developer:webhook:WebhookType.memory_created", "users:{uid}:developer:webhook_status:WebhookType.memory_created", "dev_webhook_health:{uid}:memory_created", ""},
		{usercontent.DaySummary, "users:{uid}:developer:webhook:WebhookType.day_summary", "users:{uid}:developer:webhook_status:WebhookType.day_summary", "dev_webhook_health:{uid}:day_summary", ""},
		{usercontent.ButtonEventWebhook, "users:{uid}:developer:webhook:WebhookType.button_event", "users:{uid}:developer:webhook_status:WebhookType.button_event", "dev_webhook_health:{uid}:button_event", ""},
	}
	for _, v := range vectors {
		t.Run(string(v.kind), func(t *testing.T) {
			t.Parallel()
			b := openSliceBBench(t)
			var dnsCalls int
			store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{
				Resolver: resolverFunc(func(ctx context.Context, network, host string) ([]netip.Addr, error) {
					dnsCalls++
					if network != "ip" || host != "public.example.test" {
						t.Fatalf("unexpected lookup %q %q", network, host)
					}
					return publicDNS(ctx, network, host)
				}),
			})
			call := apitest.CallForTest(t, b.owner)
			ctx := t.Context()
			key := func(template string) string { return strings.Replace(template, "{uid}", b.owner, 1) }
			legacyURL := strings.Replace(key(v.urlKey), "WebhookType.", "", 1)
			legacyToggle := strings.Replace(key(v.toggleKey), "WebhookType.", "", 1)
			dottedHealth := strings.Replace(key(v.healthKey), ":"+string(v.kind), ":WebhookType."+string(v.kind), 1)
			for _, wrongKey := range []string{legacyURL, legacyToggle, dottedHealth} {
				b.setRedis(t, wrongKey, "canary")
			}
			if raw, err := store.WebhookURL(ctx, call, v.kind); err != nil || raw != "" {
				t.Fatalf("empty setting read %q: %v", raw, err)
			}
			setting := " https://public.example.test/events?query=raw" + v.settingSuffix + " "
			if err := store.ConfigureWebhook(ctx, call, v.kind, setting); err != nil {
				t.Fatal(err)
			}
			b.assertRedis(t, key(v.urlKey), setting, true)
			b.assertRedis(t, key(v.toggleKey), "true", true)
			b.assertHealth(t, key(v.healthKey), "")

			if raw, err := store.WebhookURL(ctx, call, v.kind); err != nil || raw != setting {
				t.Fatalf("raw setting read %q: %v", raw, err)
			}
			if _, err := b.cache.Do(ctx, "HSET", key(v.healthKey), "failure_count", "29", "future_field", "keep"); err != nil {
				t.Fatal(err)
			}
			if err := store.ToggleWebhook(ctx, call, v.kind, false); err != nil {
				t.Fatal(err)
			}
			b.assertRedis(t, key(v.toggleKey), "false", true)
			if got, err := b.cache.Do(ctx, "HGET", key(v.healthKey), "failure_count"); err != nil || got.Str != "29" {
				t.Fatalf("disable changed health: %q %v", got.Str, err)
			}
			if err := store.ToggleWebhook(ctx, call, v.kind, true); err != nil {
				t.Fatal(err)
			}
			b.assertRedis(t, key(v.toggleKey), "true", true)
			b.assertHealth(t, key(v.healthKey), "keep")
			for _, wrongKey := range []string{legacyURL, legacyToggle, dottedHealth} {
				b.assertRedis(t, wrongKey, "canary", true)
			}
			if dnsCalls != 1 {
				t.Fatalf("expected one DNS call per configure and zero per toggle, got %d", dnsCalls)
			}
		})
	}
}

func (b sliceBBench) assertHealth(t *testing.T, key, future string) {
	t.Helper()
	values, err := b.cache.Do(t.Context(), "HGETALL", key)
	if err != nil || len(values.Items)%2 != 0 {
		t.Fatalf("health %q: %v", key, err)
	}
	got := map[string]string{}
	for i := 0; i < len(values.Items); i += 2 {
		got[values.Items[i].Str] = values.Items[i+1].Str
	}
	want := map[string]string{"failure_count": "0", "last_failure_at": "", "last_success_at": "1767323045",
		"last_status": "200", "last_error": "", "disabled": "0"}
	if future != "" {
		want["future_field"] = future
	}
	if !maps.Equal(got, want) {
		t.Errorf("health hash %v, want %v", got, want)
	}
	ttl, err := b.cache.Do(t.Context(), "TTL", key)
	if err != nil || ttl.Int < 604795 || ttl.Int > 604800 {
		t.Errorf("health TTL %d: %v", ttl.Int, err)
	}
}

func TestWebhookConfigurationValidationAndAtomicHealthWrite(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{
		Resolver: resolverFunc(func(_ context.Context, _, host string) ([]netip.Addr, error) {
			switch host {
			case "mixed.example.test":
				return []netip.Addr{netip.MustParseAddr("8.8.8.8"), netip.MustParseAddr("10.0.0.1")}, nil
			case "empty.example.test":
				return nil, nil
			default:
				return nil, &net.DNSError{IsNotFound: true}
			}
		}),
	})
	kit := mountEmulatorSliceB(t, b, store)
	urlKey := "users:" + b.owner + ":developer:webhook:WebhookType.audio_bytes"
	toggleKey := "users:" + b.owner + ":developer:webhook_status:WebhookType.audio_bytes"
	healthKey := "dev_webhook_health:" + b.owner + ":audio_bytes"
	const path = "/v1/users/developer/webhook/audio_bytes"
	const publicURL = "https://8.8.8.8/events,5"
	b.setRedis(t, urlKey, publicURL)
	b.setRedis(t, toggleKey, "false")
	for _, target := range []string{
		"https://mixed.example.test/events", "https://empty.example.test", "https://nxdomain.example.test",
		"https://127.0.0.1:9000/events", "https://[::ffff:10.0.0.1]/", "https://100.64.0.1",
		"https://169.254.169.254", "https://[2002:0808:0808::1]", "https://[fe80::1%25lo0]",
		"https://[invalid", "https://8.8.8.8:65536", "https://8.8.8.8:abc", "file:///tmp/synthetic",
		"wss://8.8.8.8", "relative/path", "https:///no-host",
	} {
		got := emulatorRequest(t, kit, http.MethodPost, path, `{"url":"`+target+`"}`, b.owner)
		if got.Code != 400 || !strings.Contains(got.Body.String(), "Webhook URL must be a valid public http(s) address") {
			t.Errorf("%q: got %d %s", target, got.Code, got.Body)
		}
		b.assertRedis(t, urlKey, publicURL, true)
		b.assertRedis(t, toggleKey, "false", true)
	}
	for _, clearingSetting := range []string{"", ",5", "   ,8"} {
		got := emulatorRequest(t, kit, http.MethodPost, path, `{"url":"`+clearingSetting+`"}`, b.owner)
		if got.Code != 200 {
			t.Fatalf("clear setting %q: got %d %s", clearingSetting, got.Code, got.Body)
		}
		b.assertRedis(t, urlKey, clearingSetting, true)
		b.assertRedis(t, toggleKey, "false", true)
		b.assertRedis(t, healthKey, "", false)
	}

	// A bad type on the health key must not leave a partially updated configuration.
	b.setRedis(t, healthKey, "wrong type")
	got := emulatorRequest(t, kit, http.MethodPost, path, `{"url":"`+publicURL+`"}`, b.owner)
	if got.Code != 500 {
		t.Fatalf("health type error got %d %s", got.Code, got.Body)
	}
	b.assertRedis(t, urlKey, "   ,8", true)
	b.assertRedis(t, toggleKey, "false", true)
	b.assertRedis(t, healthKey, "wrong type", true)
}

func TestWebhookConfigCompensatesWhenMarkerFlips(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{
		Resolver: resolverFunc(func(ctx context.Context, network, host string) ([]netip.Addr, error) {
			b.docs.Mark(t, b.owner, map[string]any{"wipe_status": "in_progress"})
			return publicDNS(ctx, network, host)
		}),
	})
	urlKey := "users:" + b.owner + ":developer:webhook:WebhookType.button_event"
	toggleKey := "users:" + b.owner + ":developer:webhook_status:WebhookType.button_event"
	healthKey := "dev_webhook_health:" + b.owner + ":button_event"
	if _, err := b.cache.Do(t.Context(), "HSET", healthKey, "previous", "canary"); err != nil {
		t.Fatal(err)
	}
	b.setRedis(t, urlKey, "https://old.example.test")
	b.setRedis(t, toggleKey, "false")
	kit := mountEmulatorSliceB(t, b, store)
	got := emulatorRequest(t, kit, http.MethodPost, "/v1/users/developer/webhook/button_event", `{"url":"https://new.example.test"}`, b.owner)
	if got.Code != 403 || !strings.Contains(got.Body.String(), "account_deletion_in_progress") {
		t.Fatalf("marker flipped during config: got %d %s", got.Code, got.Body)
	}
	b.assertRedis(t, urlKey, "", false)
	b.assertRedis(t, toggleKey, "", false)
	health, err := b.cache.Do(t.Context(), "EXISTS", healthKey)
	if err != nil || health.Int != 0 {
		t.Fatalf("compensation left health state: %v %v", health, err)
	}
}

func TestWebhookStatusFirstReadAndConcurrentEnable(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{})
	call := apitest.CallForTest(t, b.owner)
	togglePrefix := "users:" + b.owner + ":developer:webhook_status:WebhookType."
	urlPrefix := "users:" + b.owner + ":developer:webhook:WebhookType."
	b.setRedis(t, urlPrefix+"audio_bytes", ",5")
	b.setRedis(t, urlPrefix+"audio_bytes_websocket", "https://synthetic.example.test")
	b.setRedis(t, urlPrefix+"button_event", "https://synthetic.example.test")
	b.setRedis(t, togglePrefix+"realtime_transcript", "true")
	b.setRedis(t, togglePrefix+"memory_created", "unexpected")
	want := make(map[usercontent.WebhookType]bool, 5)
	want[usercontent.AudioBytes] = false
	want[usercontent.MemoryCreated] = false
	want[usercontent.RealtimeTranscript] = true
	want[usercontent.DaySummary] = false
	want[usercontent.ButtonEventWebhook] = true
	for range 2 {
		states, err := store.WebhookStatus(t.Context(), call)
		if err != nil || !maps.Equal(states, want) {
			t.Fatalf("status got %v, want %v: %v", states, want, err)
		}
		b.assertRedis(t, togglePrefix+"audio_bytes", "false", true)
		b.assertRedis(t, togglePrefix+"audio_bytes_websocket", "", false)
		b.assertRedis(t, togglePrefix+"button_event", "true", true)
		b.assertRedis(t, togglePrefix+"realtime_transcript", "true", true)
		b.assertRedis(t, togglePrefix+"memory_created", "unexpected", true)
		b.assertRedis(t, togglePrefix+"day_summary", "false", true)
	}
	for range 10 {
		if _, err := b.cache.Del(t.Context(), togglePrefix+"day_summary"); err != nil {
			t.Fatal(err)
		}
		var race sync.WaitGroup
		race.Go(func() {
			if _, err := store.WebhookStatus(t.Context(), call); err != nil {
				t.Error(err)
			}
		})
		race.Go(func() {
			if err := store.ToggleWebhook(t.Context(), call, usercontent.DaySummary, true); err != nil {
				t.Error(err)
			}
		})
		race.Wait()
		b.assertRedis(t, togglePrefix+"day_summary", "true", true)
	}
	// Explicit enable applies even with no URL configured and no DNS lookup.
	b.assertRedis(t, urlPrefix+"day_summary", "", false)
	b.assertHealth(t, "dev_webhook_health:"+b.owner+":day_summary", "")
}

func TestDeveloperWebhookAdaptersRefuseDeletingOwner(t *testing.T) {
	t.Parallel()
	b := openSliceBBench(t)
	b.docs.Mark(t, b.owner, map[string]any{"wipe_status": "in_progress"})
	store := usercontentstore.NewSliceB(b.base, usercontentstore.SliceBConfig{
		Resolver: resolverFunc(func(context.Context, string, string) ([]netip.Addr, error) {
			t.Fatal("DNS ran for deleting owner")
			return nil, nil
		}),
		Delivery: deliveryFunc(func(context.Context, string, string, usercontent.ButtonEvent) error {
			t.Fatal("delivery ran for deleting owner")
			return nil
		}),
	})
	ctx := t.Context()
	call := apitest.CallForTest(t, b.owner)
	const kind = usercontent.ButtonEventWebhook
	_, getErr := store.WebhookURL(ctx, call, kind)
	_, statusErr := store.WebhookStatus(ctx, call)
	for _, err := range []error{
		getErr, statusErr, store.ConfigureWebhook(ctx, call, kind, "https://synthetic.example.test"),
		store.ToggleWebhook(ctx, call, kind, true), store.ToggleWebhook(ctx, call, kind, false),
		store.ButtonEvent(ctx, call, usercontent.ButtonEvent{DeviceID: "device"}),
	} {
		if !errors.Is(err, docstore.ErrOwnerDeleting) {
			t.Errorf("got %v, want deletion marker refusal", err)
		}
	}
	b.assertRedis(t, "users:"+b.owner+":developer:webhook_status:WebhookType.button_event", "", false)
}
