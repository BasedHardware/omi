package main

import (
	"context"
	"errors"
	"testing"
	"time"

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
	check := liveSource(b.Store, clock.Fixed{}, m)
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
		if got := check(ctx, "synthetic", devwebhook.AudioBytes, ""); got != audio {
			t.Fatalf("audio=%v", got)
		}
		if got := check(ctx, "synthetic", devwebhook.RealtimeTranscript, "live"); got != transcript {
			t.Fatalf("transcript=%v", got)
		}
	}
	verify(false, false)
	put(owner, map[string]any{"deleted": false})
	verify(true, false)
	if got := value(m.sourceChecks.WithLabelValues("realtime", "no_row")); got != 4 {
		t.Fatalf("missing source checks=%v", got)
	}
	put(owner+"/deleted_conversations/live", map[string]any{"deleted": true})
	verify(true, false)
	if got := value(m.sourceChecks.WithLabelValues("realtime", "deleted")); got != 1 {
		t.Fatalf("blocked checks=%v", got)
	}
	if _, err := b.Raw.Doc(owner + "/deleted_conversations/live").Delete(ctx); err != nil {
		t.Fatal(err)
	}
	late := liveSource(b.Store, sourceRetryClock{onRetry: func() { put(card, map[string]any{"recording": true, "status": "in_progress"}) }}, m)
	if !late(ctx, "synthetic", devwebhook.RealtimeTranscript, "live") {
		t.Fatal("first transcript lost on a delayed start")
	}
	put(card, map[string]any{"recording": true})
	verify(true, false)
	if got := value(m.sourceChecks.WithLabelValues("realtime", "no_status")); got != 2 {
		t.Fatalf("pending status checks=%v", got)
	}
	row := map[string]any{"status": "in_progress", "recording": true, "id": "alias", "external_data": map[string]any{"from_segments_client_session_id": "session"}}
	put(card, row)
	verify(true, true)
	for key, value := range map[string]any{"deleted": true, "is_locked": true, "home_hidden": true, "v3_audio_erased": true, "deleted_spans": []any{1}, "send_blocked_spans": []any{1}, "claims": []any{map[string]any{}}, "sync_processing_hold": map[string]any{"held": true}} {
		row[key] = value
		put(card, row)
		verify(true, false)
		delete(row, key)
	}
	row["claims"] = []any{map[string]any{"conversation_id": "first"}, map[string]any{"conversation_id": "second"}}
	put(card, row)
	verify(true, true)
	for _, id := range []string{"live", "alias", "session", "second"} {
		path := owner + "/deleted_conversations/" + id
		put(path, map[string]any{"deleted": true})
		verify(true, false)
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
