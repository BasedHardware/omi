package main

import (
	"fmt"
	"math"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/finalization"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (f *replayRig) browserState(t *testing.T, line []any, reason, receiptID string, reopened bool) map[string]any {
	t.Helper()
	l := f.localLive
	b := l.binding
	uid := b.Owner
	stats, err := l.quiet.Queue.Stats(t.Context())
	if err != nil || len(stats.Counts) != 0 || stats.WaitingOnCustomer.Units != 0 {
		t.Fatal("unexpected queue work before the quiet wake", stats, err)
	}
	data := f.read(t, f.conv)
	session := f.read(t, f.session)
	job := f.read(t, "conversation_finalization_jobs/"+finalization.QuietID(finalization.Ref{Owner: uid, ID: b.Conversation}))
	links := map[string]any{}
	for _, name := range []string{b.Conversation, "home_feed_control"} {
		link := f.read(t, f.user+"/episode_links/"+name)
		if name == "home_feed_control" {
			if len(liveValue[string](t, link["generation"])) != 32 {
				t.Fatal("generation")
			}
			link["generation"] = "generation"
		}
		links[name] = link
	}
	var recovery map[string]any
	if path := f.user + "/conversation_recovery_state/stale_in_progress"; f.Exists(t, path) {
		recovery = f.read(t, path)
		wake := f.wall.Now()
		if f.wallTime.pending != nil {
			wake = f.wallTime.base.Add(7 * time.Second)
		}
		wait := liveValue[time.Time](t, recovery["not_before"]).Sub(wake)
		if wait > time.Minute || wait < time.Minute-2*time.Second {
			t.Fatal("recovery delay", wait)
		}
	}
	if reason != "" {
		ext := liveValue[map[string]any](t, data["external_data"])
		sameTrace(t, ext["conversation_finalization_reason"], reason)
		delete(ext, "conversation_finalization_reason")
	}
	openBrowser(t, l, data, line, reopened)
	normalizeTimes(t, uid, data, session, job, recovery)
	pointer, exists, err := l.receipts.Get(t.Context(), "users:"+uid+":in_progress_memory_id")
	if err != nil || !exists {
		t.Fatal("pointer", err)
	}
	raw, exists, err := l.receipts.Get(t.Context(), "end_checkpoint:"+uid+":"+receiptID)
	if err != nil {
		t.Fatal(err)
	}
	var receipt any
	if exists {
		receipt = liveJSON(t, []byte(raw))
	}
	state := map[string]any{"conversation": data, "links": links, "session": session, "quiet": job, "recovery": recovery, "pointer": pointer, "receipt": receipt}
	if l.archive != nil {
		f.archiveState(t, state, data)
	}
	return state
}

func normalizeTimes(t *testing.T, uid string, data, session, job, recovery map[string]any) {
	t.Helper()
	for _, doc := range []map[string]any{session, job} {
		sameTrace(t, doc["uid"], uid)
		doc["uid"] = "owner"
	}
	sameTrace(t, session["lease_expires_at"], liveValue[time.Time](t, session["updated_at"]).Add(300*time.Second))
	start := liveValue[time.Time](t, data["started_at"])
	sameTrace(t, data["home_started_at"], start)
	sameTrace(t, data["home_sort_at"], start)
	sameTrace(t, job["due_at"], start.Add(time.Duration(liveValue[float64](t, job["quiet_timeout_seconds"]))*time.Second))
	sameTrace(t, job["due_at"], job["reconcile_after_at"])
	for _, doc := range []map[string]any{session, job, data, recovery} {
		for key, v := range doc {
			if _, ok := v.(time.Time); ok {
				doc[key] = "time"
			}
		}
	}
}

func openBrowser(t *testing.T, l *localReplay, data map[string]any, line []any, reopened bool) {
	t.Helper()
	codec := crypt.New(l.secret)
	for _, key := range []string{"user_corrections", "transcript_segments", "home_display"} {
		open := codec.OpenProtectedJSON
		if key == "home_display" {
			open = codec.Open
		}
		raw, err := open(l.binding.Owner, liveValue[string](t, data[key]))
		if err != nil {
			t.Fatal(err)
		}
		data[key] = liveJSON(t, raw)
	}
	for _, key := range []string{"home_display_version", "home_source_version"} {
		if len(liveValue[string](t, data[key])) != 32 {
			t.Fatal(key)
		}
		data[key] = "version"
	}
	var diagnostics []map[string]any
	if raw, ok := data["owner_recognition_diagnostics"].(map[string]any); ok {
		for _, item := range liveValue[[]any](t, raw["live"]) {
			diag := liveValue[map[string]any](t, item)
			if diag["scope"] != nil && diag["scope"] != "" {
				diagnostics = append(diagnostics, diag)
			}
			sameTrace(t, diag["uid"], l.binding.Owner)
			if len(liveValue[string](t, diag["socket"])) != 36 {
				t.Fatal("socket")
			}
			diag["uid"], diag["socket"] = "owner", "socket"
		}
	}
	words := liveValue[[]any](t, data["transcript_segments"])
	if len(words) == 0 {
		sameTrace(t, data["recorded_start"], data["started_at"])
		sameTrace(t, data["recorded_end"], data["started_at"])
		return
	}
	switched := len(diagnostics) == 1 && len(words) == 2
	if !switched {
		sameTrace(t, len(diagnostics), len(words))
	}
	var scopes, names []string
	for i, item := range words {
		stored := liveValue[map[string]any](t, item)
		if line != nil {
			sent := liveValue[map[string]any](t, line[i])
			for key, v := range sent {
				sameTrace(t, stored[key], v)
			}
			normalizeWord(t, sent, i)
		}
		scope := liveValue[string](t, stored["speaker_id_scope"])
		scopes = append(scopes, scope)

		compareLiveClock(t, data, stored, i, len(words), reopened)
		normalizeWord(t, stored, i)
		name := liveValue[string](t, stored["speaker_id_scope"])
		names = append(names, name)
		if !switched {
			normalizeScopes(t, diagnostics[i], []string{scope}, []string{name})
		}
	}
	if switched {
		normalizeScopes(t, diagnostics[0], scopes, names)
	}
	slices.Sort(scopes)
	sameTrace(t, data["recording_speaker_scopes"], scopes)
	data["recording_speaker_scopes"] = names
	sameTrace(t, data["last_activity_at"], data["recorded_end"])
	sameTrace(t, data["last_speech_at"], data["recorded_end"])
}

func normalizeScopes(t *testing.T, diag map[string]any, scopes, names []string) {
	t.Helper()
	sameTrace(t, diag["scope"], scopes[len(scopes)-1])
	sameTrace(t, diag["scopes"], scopes)
	diag["scope"], diag["scopes"] = names[len(names)-1], names
}

func normalizeWord(t *testing.T, word map[string]any, i int) {
	t.Helper()
	if len(liveValue[string](t, word["id"])) != 36 || len(liveValue[string](t, word["speaker_id_scope"])) != 34 {
		t.Fatal("ids")
	}
	suffix := ""
	if i > 0 {
		suffix = fmt.Sprint(i)
	}
	word["id"], word["speaker_id_scope"] = "word"+suffix, "scope"+suffix
	word["end"] = math.Round((liveValue[float64](t, word["end"])-liveValue[float64](t, word["start"]))*1e5) / 1e5
	word["start"] = 0
}

func compareLiveClock(t *testing.T, data, stored map[string]any, i, n int, reopened bool) {
	t.Helper()
	origin := float64(liveValue[time.Time](t, data["started_at"]).UnixMicro()) / 1e6
	if data["uses_custom_stt"] == true {
		for _, side := range []string{"start", "end"} {
			if _, ok := stored["audio_capture_"+side]; ok {
				t.Fatal("custom capture")
			}
			at := float64(liveValue[time.Time](t, data["recorded_"+side]).UnixMicro()) / 1e6
			if math.Abs(at-origin-liveValue[float64](t, stored[side])) > .000002 {
				t.Fatal("client clock")
			}
		}
		return
	}
	captureStart := liveValue[float64](t, stored["audio_capture_start"])
	for _, side := range []string{"start", "end"} {
		key := "audio_capture_" + side
		capture := liveValue[float64](t, stored[key])
		pos := liveValue[float64](t, stored[side])
		recorded := float64(liveValue[time.Time](t, data["recorded_"+side]).UnixMicro()) / 1e6
		outer := side == "start" && i == 0 || side == "end" && i == n-1
		if reopened {
			if math.Abs(recorded-origin-pos) > .000002 || math.Abs(capture-recorded-12) > .000002 {
				t.Fatal("reopened clock")
			}
			stored[key] = math.Round((capture-captureStart)*1e5) / 1e5
			continue
		}
		if outer && math.Abs(origin+pos-recorded) > .000002 || math.Abs(origin+pos-capture-1) > .000002 {
			t.Fatal("clock", side)
		}
		stored[key] = math.Round((capture-origin-liveValue[float64](t, stored["start"]))*1e5) / 1e5
	}
}
