package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionprivacy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSyncUploadTargetFence(t *testing.T) {
	const root = "users/" + uploadOwner + "/"
	item := recordedUploads(t)[0]
	for _, name := range []string{"tombstone", "late", "merge", "chain", "cycle", "missing", "deleted-target"} {
		t.Run(name, func(t *testing.T) {
			f := openUpload(t)
			f.put(t, root+"conversations/a", map[string]any{"deleted": false})
			tomb := func() {
				f.put(t, root+"deleted_conversations/a", map[string]any{"deleted_at": time.Unix(1800000000, 0)})
			}
			donor := func(from, to string) {
				f.put(t, root+"conversations/"+from, map[string]any{"deleted": true, "sync_merged_into": to})
			}
			switch name {
			case "tombstone":
				tomb()
			case "late":
				f.objects.afterOriginal = tomb
			case "missing":
				donor("a", "gone")
			case "cycle":
				donor("a", "b")
				donor("b", "a")
			default:
				donor("a", "c")
				if name == "chain" {
					donor("a", "b")
					donor("b", "c")
				}
				f.put(t, root+"conversations/c", map[string]any{"deleted": false})
				if name == "deleted-target" {
					f.put(t, root+"deleted_conversations/c", map[string]any{"deleted": true})
				}
			}
			out := f.post(t, item, "?conversation_id=a")
			if name == "merge" || name == "chain" {
				var target string
				err := f.b.audioPool.QueryRow(t.Context(), `SELECT metadata->>'conversation_id' FROM session_chunks`).Scan(&target)
				if out.Code != 202 || err != nil || target != "c" {
					t.Fatalf("status %d bound to %q: %v", out.Code, target, err)
				}
				return
			}
			if out.Code != 409 || len(f.objects.staged) != 0 {
				t.Fatalf("target fence %d: %s", out.Code, out.Body)
			}
			f.counts(t, 0, 0)
		})
	}
}

func TestSyncSilentPurge(t *testing.T) {
	f := openUpload(t)
	item := recordedUploads(t)[4]
	f.put(t, "users/"+uploadOwner+"/conversations/quiet", map[string]any{"deleted": false})
	if out := f.post(t, item, "?conversation_id=quiet"); out.Code != 202 || len(f.objects.staged) != 1 {
		t.Fatalf("silent admission %d %s", out.Code, out.Body)
	}
	privacy := sessionprivacy.New(f.b.audioPool)
	if err := privacy.EnqueueConversation(t.Context(), uploadOwner, "quiet"); err != nil {
		t.Fatal(err)
	}
	remove := func(_ context.Context, uid, key string) error {
		if uid != uploadOwner || key == "" {
			return errors.New("wrong deletion scope")
		}
		delete(f.objects.staged, session.IdempotencyKey(key))
		return nil
	}
	erase := sessionprivacy.Eraser{Remove: remove, Begin: func(context.Context, string) (bool, func(context.Context) error, error) {
		return false, func(context.Context) error { return nil }, nil
	}}
	for range 2 {
		if ok, err := privacy.Purge(t.Context(), erase); !ok || err != nil {
			t.Fatal(ok, err)
		}
	}
	if len(f.objects.staged) != 0 {
		t.Fatal("silent original survived purge")
	}
	f.counts(t, 1, 0)
}

func TestSyncUploadClockSkewAndDefaults(t *testing.T) {
	for _, skew := range []int{1, 600, 601} {
		t.Run(fmt.Sprint(skew), func(t *testing.T) {
			f := openUpload(t)
			f.put(t, "users/"+uploadOwner, map[string]any{"new_free_transcription_grant": true})
			item := recordedUploads(t)[0]
			name := fmt.Sprintf("audio_omimobilebatch_pcm16_16000_%d.bin", 1800000100+skew)
			item.Files = map[string][]byte{name: item.Files["audio_omimobilebatch_pcm16_16000_1800000000.bin"]}
			out := f.post(t, item, "")
			if skew > 600 {
				if out.Code != 400 || len(f.objects.staged) != 0 {
					t.Fatalf("untrusted skew: %d", out.Code)
				}
				return
			}
			if skew == 600 && !strings.Contains(out.Body.String(), "bp_go_abe8bdf71c571a50747c7c6a4ba9e32c35a53818166478ddf0ace33c13c844e7") {
				t.Fatal("skew changed Python upload handle")
			}
			var start float64
			var id string
			err := f.b.audioPool.QueryRow(t.Context(), `SELECT capture_start_s,content_id FROM session_chunks JOIN session_external_receipts USING(uid)`).Scan(&start, &id)
			if out.Code != 202 || err != nil || start != float64(1800000100+skew) || !bytes.Contains(f.objects.staged[session.OriginalKey(id, 2)], []byte(name)) {
				t.Fatalf("capture start %f status %d: %v", start, out.Code, err)
			}
		})
	}
}

func TestSyncFreshRestrictions(t *testing.T) {
	item := recordedUploads(t)[0]
	now := time.Unix(1800000100, 0).UTC()
	for _, name := range []string{"expired", "below", "daily", "three-day", "weekly", "exempt", "malformed", "unlimited"} {
		t.Run(name, func(t *testing.T) {
			f := openUpload(t)
			f.b.redis = redistest.Open(t, os.Getenv)
			t.Setenv("FAIR_USE_ENABLED", "true")
			t.Setenv("FAIR_USE_KILL_SWITCH", "false")
			t.Setenv("FAIR_USE_EXEMPT_UIDS", "")
			t.Setenv("MAX_DAILY_AUDIO_HOURS", "30")
			f.put(t, "users/"+uploadOwner+"/conversations/live", map[string]any{"client_device_id": "ios_0123abcd", "started_at": now.Add(-time.Minute)})
			var until any = now.Add(300 * time.Second)
			age, ms := time.Hour, 7200001
			switch name {
			case "expired":
				until = now.Add(-time.Second)
			case "malformed":
				until = "unknown"
			case "below":
				ms = 7200000
			case "three-day":
				age, ms = 48*time.Hour, 28800001
			case "weekly":
				age, ms = 100*time.Hour, 36000001
			case "exempt":
				t.Setenv("FAIR_USE_EXEMPT_UIDS", uploadOwner)
			case "unlimited":
				f.put(t, "users/"+uploadOwner, map[string]any{"subscription": map[string]any{"plan": "unlimited", "status": "active", "current_period_end": int64(1900000000)}})
			}
			f.put(t, "users/"+uploadOwner+"/fair_use_state/current", map[string]any{"stage": "restrict", "restrict_until": until})
			z, h := "fair_use:v2:speech:sync_fresh:"+uploadOwner, "fair_use:v2:bucket:sync_fresh:"+uploadOwner
			member := redistest.Unique(t, "minute-")
			do := func(args ...string) {
				if _, err := f.b.redis.Do(t.Context(), args...); err != nil {
					t.Fatal(err)
				}
			}
			do("ZADD", z, fmt.Sprint(now.Add(-age).Unix()), member)
			defer do("ZREM", z, member)
			do("HSET", h, member, fmt.Sprint(ms))
			defer do("HDEL", h, member)
			f.bind(t)
			out := f.post(t, item, "?conversation_id=live")
			if name == "daily" || name == "three-day" || name == "weekly" {
				if out.Code != 429 || out.Header().Get("Retry-After") != "300" || len(f.objects.staged) > 0 {
					t.Fatalf("restriction %d %s", out.Code, out.Body)
				}
			} else if out.Code != 202 || !strings.Contains(out.Body.String(), `"lane":"fresh"`) {
				t.Fatalf("fresh %d %s", out.Code, out.Body)
			}
		})
	}
}
