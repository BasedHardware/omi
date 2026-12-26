package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io/fs"
	"os"
	"path"
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdprojection"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func (f *replayRig) useArchive(t *testing.T) {
	t.Helper()
	root, err := os.OpenRoot(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { closeQuietly(root) })
	f.localLive.archive = root
	f.localLive.projection = pushdprojection.Debt{Docs: f.Store, Clock: f.wall}
	user := f.read(t, f.user)
	user["private_cloud_sync_enabled"] = true
	f.set(t, f.user, user)
}

func (f *replayRig) archiveState(t *testing.T, state, data map[string]any) {
	t.Helper()
	l := f.localLive
	writers := liveValue[map[string]any](t, data["listen_audio_writers"])
	if len(writers) > 0 {
		for key, value := range writers {
			if len(key) != 32 || len(liveValue[string](t, value)) != 32 || len(writers) != 1 {
				t.Fatal("writer")
			}
		}
		data["listen_audio_writers"] = map[string]string{"writer": "process"}
		if entries, err := fs.ReadDir(l.archive.FS(), "."); err != nil || len(entries) > 0 {
			t.Fatal("objects before audio", err)
		}
		return
	}
	b := l.binding
	keys, err := json.Marshal([]string{b.Owner, b.Conversation})
	if err != nil {
		t.Fatal(err)
	}
	job := f.read(t, fmt.Sprintf("record_projection_rebuild_jobs/%x", sha256.Sum256(keys)))
	sameTrace(t, job["owner_id"], b.Owner)
	sameTrace(t, job["requested_at"], f.wall.Now())
	job["owner_id"], job["requested_at"] = "owner", "time"
	state["projection"] = job
	state["archive"] = l.objects(t)
}

func (l *localReplay) readObject(t *testing.T, prefix string) (string, []byte, map[string]any) {
	t.Helper()
	pattern := "demo-archive/" + prefix + "/*/*/*/0/*/0/*.bin.enc"
	matches, err := fs.Glob(l.archive.FS(), pattern)
	if err != nil || len(matches) != 1 {
		t.Fatal("object", matches, err)
	}
	name := matches[0]
	raw, err := l.archive.ReadFile(name)
	if err != nil {
		t.Fatal(err)
	}
	plain, n, err := crypt.New(l.secret).OpenAudioChunk(l.binding.Owner, raw)
	if err != nil || n != len(raw) {
		t.Fatal("seal", err)
	}
	meta, err := l.archive.ReadFile(".metadata/" + name + ".json")
	if err != nil {
		t.Fatal(err)
	}
	fields := liveValue[map[string]any](t, liveJSON(t, meta))
	sum := sha256.Sum256(plain)
	digest := hex.EncodeToString(sum[:])
	sameTrace(t, fields["sha256"], digest)
	sameTrace(t, path.Base(name), digest+".bin.enc")
	return name, plain, fields
}

func (l *localReplay) objects(t *testing.T) map[string]any {
	t.Helper()
	media, pcm, meta := l.readObject(t, "raw-live")
	if !bytes.Equal(pcm, bytes.Repeat([]byte{16, 0}, 16000)) {
		t.Fatal("original PCM")
	}
	file, raw, manifestMeta := l.readObject(t, "audio-outbox")
	manifest := liveValue[map[string]any](t, liveJSON(t, raw))
	ref := liveValue[map[string]any](t, manifest["media"])
	stat, err := l.archive.Stat(media)
	if err != nil {
		t.Fatal(err)
	}
	sameTrace(t, ref["generation"], strconv.FormatInt(stat.ModTime().UnixNano(), 10))
	sameTrace(t, "demo-archive/"+liveValue[string](t, ref["path"]), media)
	ref["path"], ref["generation"] = "media", "generation"
	manifestMeta["sha256"] = "manifest"
	capture := liveValue[map[string]any](t, manifest["capture"])
	start := liveValue[float64](t, capture["capture_start"])
	sameTrace(t, capture["capture_end"], start+1)
	frame := liveValue[map[string]any](t, liveValue[[]any](t, manifest["frames"])[0])
	sameTrace(t, frame, manifest["capture_end_checkpoint"])
	sameTrace(t, frame["start"], start)
	frame["start"] = 0
	manifest["capture_end_checkpoint"] = frame
	session := liveValue[string](t, capture["capture_session_id"])
	if len(session) != 32 {
		t.Fatal("capture session")
	}
	for prefix, name := range map[string]string{"raw-live": media, "audio-outbox": file} {
		sameTrace(t, path.Dir(name), fmt.Sprintf("demo-archive/%s/%s/%s/%d/0/%s/0", prefix, l.binding.Owner, l.binding.Conversation, int64(start/3600), session))
	}
	for key, value := range map[string]any{"capture_start": 0, "capture_end": 1, "capture_session_id": "session"} {
		text := fmt.Sprint(capture[key])
		if n, ok := capture[key].(float64); ok {
			text = strconv.FormatFloat(n, 'f', -1, 64)
		}
		sameTrace(t, meta[key], text)
		capture[key], meta[key] = value, fmt.Sprint(value)
	}
	return map[string]any{"metadata": map[string]any{"raw-live": meta, "audio-outbox": manifestMeta}, "manifest": manifest}
}
