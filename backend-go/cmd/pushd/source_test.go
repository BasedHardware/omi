package main

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/historygate"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/devwebhook"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type sourceRetryClock struct {
	clock.Fixed
	onRetry func()
}

func (c sourceRetryClock) After(d time.Duration) <-chan time.Time {
	if d != 50*time.Millisecond {
		panic("unexpected source retry delay")
	}
	c.onRetry()
	return c.Fixed.After(d)
}

func TestLiveSourceUsesCurrentOwnerAndRecording(t *testing.T) {
	b := docstoretest.Open(t)
	ctx := t.Context()
	m := newMetrics()
	check := liveSource(b.Store, clock.Fixed{}, m, nil)
	put := func(path string, fields map[string]any) {
		t.Helper()
		if _, err := b.Raw.Doc(path).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	const owner = "users/synthetic"
	const card = owner + "/conversations/live"
	verify := func(audio, transcript bool) {
		t.Helper()
		if got := check(ctx, "synthetic", devwebhook.AudioBytes, "live"); got != audio {
			t.Fatalf("audio=%v", got)
		}
		if got := check(ctx, "synthetic", devwebhook.RealtimeTranscript, "live"); got != transcript {
			t.Fatalf("transcript=%v", got)
		}
	}
	verify(false, false)
	put(owner, map[string]any{"deleted": false})
	verify(false, false)
	if got := value(m.sourceChecks.WithLabelValues("realtime", "no_row")); got != 8 {
		t.Fatalf("missing source checks=%v", got)
	}
	put(owner+"/deleted_conversations/live", map[string]any{"deleted": true})
	verify(false, false)
	if got := value(m.sourceChecks.WithLabelValues("realtime", "deleted")); got != 2 {
		t.Fatalf("blocked checks=%v", got)
	}
	if _, err := b.Raw.Doc(owner + "/deleted_conversations/live").Delete(ctx); err != nil {
		t.Fatal(err)
	}
	late := liveSource(b.Store, sourceRetryClock{onRetry: func() { put(card, map[string]any{"recording": true, "status": "in_progress"}) }}, m, nil)
	if !late(ctx, "synthetic", devwebhook.RealtimeTranscript, "live") {
		t.Fatal("first transcript lost on a delayed start")
	}
	put(card, map[string]any{"recording": true})
	verify(false, false)
	if got := value(m.sourceChecks.WithLabelValues("realtime", "no_status")); got != 4 {
		t.Fatalf("pending status checks=%v", got)
	}
	row := map[string]any{"status": "in_progress", "recording": true, "id": "alias", "external_data": map[string]any{"from_segments_client_session_id": "session"}}
	put(card, row)
	verify(true, true)
	for key, value := range map[string]any{"sync_bridge_pending": true, "v3_claims_transferred_to": "elsewhere", "data_protection_level": "private", "capture_time_trust": "untrusted", "v3_derived": true, "owner_uid": "other", "deleted": true, "is_locked": true, "home_hidden": true, "v3_audio_erased": true, "deleted_spans": []any{1}, "send_blocked_spans": []any{1}, "claims": []any{map[string]any{}}, "sync_processing_hold": map[string]any{"held": true}} {
		row[key] = value
		put(card, row)
		verify(false, false)
		delete(row, key)
	}
	row["claims"] = []any{map[string]any{"conversation_id": "first"}, map[string]any{"conversation_id": "second"}}
	put(card, row)
	verify(true, true)
	for _, id := range []string{"live", "alias", "session", "second"} {
		path := owner + "/deleted_conversations/" + id
		put(path, map[string]any{"deleted": true})
		verify(false, false)
		if _, err := b.Raw.Doc(path).Delete(ctx); err != nil {
			t.Fatal(err)
		}
	}
	verify(true, true)
	put("account_deletions/synthetic", map[string]any{"wipe_status": "pending_deletion"})
	verify(false, false)
}

func TestSourceReadHasOnlyOneRetry(t *testing.T) {
	for _, first := range []string{"read_failed", "no_row", "no_status", "hidden", "deleted"} {
		t.Run(first, func(t *testing.T) {
			for _, ready := range []bool{false, true} {
				m := newMetrics()
				calls := 0
				allowed := checkSource(t.Context(), clock.Fixed{}, m, "realtime", func() (string, error) {
					calls++
					if ready && calls > 1 {
						return "allowed", nil
					}
					if first == "read_failed" {
						return "allowed", errors.New("short read failure")
					}
					return first, nil
				})
				retry := first == "read_failed" || first == "no_row" || first == "no_status"
				want := 1
				if retry {
					want++
				}
				if allowed != (retry && ready) || calls != want {
					t.Fatalf("ready=%v allowed=%v checks=%d", ready, allowed, calls)
				}
				if got := value(m.sourceChecks.WithLabelValues("realtime", first)); got < 1 {
					t.Fatal("missing source counter")
				}
			}
		})
	}
}

func TestSourceCancelledBeforeFirstRead(t *testing.T) {
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if checkSource(ctx, clock.Fixed{}, newMetrics(), "realtime", func() (string, error) {
		t.Fatal("unexpected read")
		return "allowed", nil
	}) {
		t.Fatal("allowed cancelled source")
	}
}

func TestLiveSourceHistoryAndBackingRows(t *testing.T) {
	b := docstoretest.Open(t)
	ctx := t.Context()
	now := time.Date(2026, time.December, 20, 0, 0, 0, 0, time.UTC)
	rule, ok := historygate.ParseSettings(`{"days":30,"audience":"all_free","stage":"hide","starts_on":"2026-12-01","min_version":{"ios":"1.0.700"}}`)
	if !ok {
		t.Fatal("history settings")
	}
	check := liveSource(b.Store, clock.Fixed{T: now}, newMetrics(), func(context.Context, string) historygate.Settings { return rule })
	put := func(path string, fields map[string]any) {
		t.Helper()
		if _, err := b.Raw.Doc("users/test"+path).Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
	}
	expect := func(id string, want bool) {
		t.Helper()
		for _, hook := range []devwebhook.Webhook{devwebhook.AudioBytes, devwebhook.RealtimeTranscript} {
			if got := check(ctx, "test", hook, id); got != want {
				t.Fatalf("%s allowed=%v, want %v", hook, got, want)
			}
		}
	}
	told := now.AddDate(0, 0, -10)
	profile := map[string]any{"subscription": map[string]any{"plan": "basic", "status": "active"}, "free_history_notice_at": told, "free_history_starts_at": told}
	put("", profile)
	put("/client_devices/device", map[string]any{"platform": "ios", "app_version": "1.0.700"})
	expect("", false)
	const path = "/conversations/card"
	row := map[string]any{"status": "completed", "created_at": now.AddDate(0, 0, -31)}
	put(path, row)
	expect("card", false)
	row["status"] = "in_progress"
	put(path, row)
	expect("card", true)
	row["status"] = "completed"
	profile["subscription"] = map[string]any{"plan": "unlimited", "status": "active", "current_period_end": now.Add(time.Hour).Unix()}
	put("", profile)
	put(path, row)
	expect("card", true)
	row["v3_derived"] = true
	row["v3_recording_ids"] = []string{"recording"}
	put(path, row)
	expect("card", false)
	const backing = "/conversations/recording"
	source := map[string]any{"recording": true, "status": "in_progress", "capture_time_trust": "untrusted", "started_at": now}
	put(backing, source)
	expect("card", false)
	profile["first_device_paired_at"] = told
	put("", profile)
	expect("card", true)
	source["sync_bridge_pending"] = true
	source["starred"] = true
	put(backing, source)
	expect("card", false)
	delete(source, "sync_bridge_pending")
	source["sync_merged_from"] = []string{"card"}
	put(backing, source)
	expect("card", false)
	delete(source, "sync_merged_from")
	source["sync_merged_into"] = "card"
	source["deleted"] = true
	source["discarded"] = true
	put(backing, source)
	expect("recording", false)
	expect("card", true)
	put("/deleted_conversations/recording", map[string]any{"deleted": true})
	expect("card", false)
}
