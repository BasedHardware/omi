package main

import (
	"bytes"
	"context"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncaudio"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestSyncAudioSelection(t *testing.T) {
	reg := registeredUnits()
	if _, err := reg.resolve(ModeReadOnly, []string{synchttp.AudioName}); err == nil {
		t.Fatal("read-only admitted audio")
	}
	all, err := reg.resolve(ModeFull, []string{synchttp.AudioName})
	if err != nil || len(all) != 1 || len(all[0].Declaration.Routes) != 3 {
		t.Fatal(err)
	}
	for _, route := range all[0].Declaration.Routes {
		key := RouteKey{route.Method, route.Pattern}
		got, err := reg.resolveRoutes(ModeRoutes, []string{synchttp.AudioName}, map[RouteKey]bool{key: true})
		if err != nil || len(got[0].Declaration.Routes) != 1 || route.Policy.Deletion != apix.GateEnforced || !strings.HasPrefix(route.Pattern, "/v1/sync/audio/") {
			t.Fatal(key, err)
		}
	}
}

type audioCase struct {
	Name     string            `json:"name"`
	Path     string            `json:"path"`
	Method   string            `json:"method"`
	Header   string            `json:"header"`
	Status   int               `json:"status"`
	Artifact bool              `json:"artifact"`
	Body     any               `json:"body"`
	Data     string            `json:"data"`
	Headers  map[string]string `json:"headers"`
}

type audioGate struct{ blocked bool }

func (g *audioGate) Status(context.Context, string) (apix.Marker, error) {
	return apix.Marker{Exists: g.blocked, Status: "pending_deletion"}, nil
}

func sampleAudio(fp string) map[string]any {
	return map[string]any{"audio_files": []any{map[string]any{"id": "part", "chunk_timestamps": []float64{1, 1.001}, "duration": 3.0, "legacy_ids": []string{"old"}}},
		"started_at": time.Date(2026, 12, 1, 12, 0, 0, 123456000, time.UTC),
		"conversation_audio_artifact_fingerprint": fp, "conversation_audio": map[string]any{"audio_files_fingerprint": fp, "duration": 3.0, "captured_duration": 3.0,
			"spans": []any{map[string]any{"file_id": "part", "len": 3.0, "wall_offset": 0.0, "artifact_offset": 0.0}}}}
}

func audioRequest(t *testing.T, h http.Handler, uid string, tc audioCase) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequestWithContext(t.Context(), tc.Method, "/v1/sync/audio/conv/"+tc.Path, nil)
	if uid != "" {
		req.Header.Set("Authorization", apitest.Bearer(uid))
	}
	if tc.Header != "" {
		req.Header.Set("Range", tc.Header)
	}
	w := httptest.NewRecorder()
	h.ServeHTTP(w, req)
	return w
}

func sameAudioJSON(t *testing.T, a, b any) bool {
	t.Helper()
	left, err := json.Marshal(a)
	if err != nil {
		t.Fatal(err)
	}
	right, err := json.Marshal(b)
	if err != nil {
		t.Fatal(err)
	}
	return bytes.Equal(left, right)
}

func checkAudio(t *testing.T, w *httptest.ResponseRecorder, tc audioCase) {
	t.Helper()
	if w.Code != tc.Status {
		t.Fatalf("%s got %d %q, want %d", tc.Name, w.Code, w.Body.String(), tc.Status)
	}
	if tc.Body != nil {
		var got any
		if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil || !sameAudioJSON(t, got, tc.Body) {
			t.Fatalf("%s got %s want %v", tc.Name, w.Body, tc.Body)
		}
		return
	}
	if hex.EncodeToString(w.Body.Bytes()) != tc.Data {
		t.Fatalf("bytes got %x want %s", w.Body.Bytes(), tc.Data)
	}
	for k, v := range tc.Headers {
		if w.Header().Get(k) != v {
			t.Errorf("%s got %q want %q", k, w.Header().Get(k), v)
		}
	}
}

func TestSyncAudioMatchesPython(t *testing.T) {
	raw, err := os.ReadFile("testdata/syncaudio/python.json")
	if err != nil {
		t.Fatal(err)
	}
	var golden struct {
		Fingerprint string      `json:"fingerprint"`
		Source      string      `json:"source"`
		Legacy      string      `json:"legacy"`
		Cases       []audioCase `json:"cases"`
	}
	if err = json.Unmarshal(raw, &golden); err != nil || len(golden.Cases) < 23 || len(golden.Source) != 64 {
		t.Fatal(err)
	}
	db := docstoretest.Open(t)
	doc := db.Raw.Doc("users/owner/conversations/conv")
	gate := &audioGate{}
	player, media := audioPlayer(t, db)
	h := audioHandlerForTest(t, db, player, gate)
	for _, tc := range golden.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			row := sampleAudio(golden.Fingerprint)
			media.missing.Store(tc.Name == "missing_chunks")
			media.terminal.Store(tc.Name == "terminal")
			media.legacy.Store(tc.Name == "filename_clock")
			switch tc.Name {
			case "filename_clock":
				row["audio_files"] = []any{map[string]any{"id": "part", "chunk_timestamps": []float64{1}, "source_fingerprint": golden.Legacy}}
			case "pcm":
				row["audio_files"] = []any{map[string]any{"id": "part", "chunk_timestamps": []float64{1, 1.001}, "source_fingerprint": golden.Source}}
			case "no_audio", "empty":
				row = map[string]any{"audio_files": []any{}}
			case "deleted":
				row["deleted"] = true
			case "locked":
				row["is_locked"] = true
			case "no_stamps":
				row["audio_files"] = []any{map[string]any{"id": "part"}}
			}
			if _, e := doc.Set(t.Context(), row); e != nil {
				t.Fatal(e)
			}
			uid := "owner"
			if tc.Name == "absent" {
				uid = "other"
			}
			player.Artifacts = tc.Artifact
			before := media.reads.Load()
			w := audioRequest(t, h, uid, tc)
			checkAudio(t, w, tc)
			if tc.Status == 416 && media.reads.Load() != before {
				t.Error("invalid range read object bytes")
			}
			if tc.Status == 206 && media.ranged.Load() == 0 {
				t.Error("missing provider Range")
			}
		})
	}
	if media.writes.Load() != 1 {
		t.Fatalf("WAV publishes: %d", media.writes.Load())
	}
}

func audioHandlerForTest(t *testing.T, db docstoretest.Bench, p *syncaudio.Player, g apix.Gate) http.Handler {
	t.Helper()
	u, err := synchttp.AudioUnit(syncaudio.Reader{Docs: db.Store}, p)
	if err != nil {
		t.Fatal(err)
	}
	return apitest.Open(t, u, apitest.Deps{Gate: g, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity}).Handler()
}

func TestSyncAudioFencesAndUnsupportedRequests(t *testing.T) {
	db := docstoretest.Open(t)
	doc := db.Raw.Doc("users/owner/conversations/conv")
	gate := &audioGate{}
	p, media := audioPlayer(t, db)
	h := audioHandlerForTest(t, db, p, gate)
	set := func(row map[string]any) {
		t.Helper()
		if _, err := doc.Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	base := sampleAudio("stale")
	set(base)
	check := func(uid, path string, status int) {
		t.Helper()
		w := audioRequest(t, h, uid, audioCase{Method: "GET", Path: path})
		if w.Code != status || strings.Contains(w.Body.String(), "storage.googleapis.com") {
			t.Fatalf("%s got %d %s want %d", path, w.Code, w.Body, status)
		}
	}
	p.Artifacts = true
	check("", "part", 401)
	gate.blocked = true
	check("owner", "part", 403)
	gate.blocked = false
	set(map[string]any{"audio_files": base["audio_files"], "recording_pieces": []any{}})
	check("owner", "part", 503)
	set(map[string]any{"audio_files": []any{map[string]any{"id": "part", "recording_id": "recording"}}})
	check("owner", "part", 503)
	if media.calls.Load() != 0 {
		t.Fatal("unadmitted audio touched GCS")
	}
	set(base)
	check("owner", "urls", 503)
	media.missing.Store(true)
	check("owner", "part", 503)
	p.Artifacts = false
	check("owner", "part?format=pcm", 404)
	media.missing.Store(false)
	set(map[string]any{"audio_files": []any{map[string]any{"id": "part", "chunk_timestamps": []float64{1, 1.001}, "source_fingerprint": "stale"}}})
	check("owner", "part", 503)
	if media.writes.Load() != 0 {
		t.Fatal("published stale manifest")
	}
	set(base)
	db.Mark(t, "owner", map[string]any{"wipe_status": "pending_deletion"})
	before := media.calls.Load()
	check("owner", "part", 503)
	if media.calls.Load() != before {
		t.Fatal("stale open gate bypassed deletion snapshot")
	}
	db.Mark(t, "owner", map[string]any{"wipe_status": "cancelled"})
	// A destructive operation starting during merge must prevent the insert,
	// even if admission allowed the request.
	p.Artifacts = false
	onRead := func() {
		if _, err := db.Raw.Doc("account_deletions/owner").Set(t.Context(), map[string]any{"wipe_status": "pending_deletion"}); err != nil {
			t.Error(err)
		}
	}
	media.onRead.Store(&onRead)
	check("owner", "part", 503)
	media.onRead.Store(nil)
	if media.writes.Load() != 0 {
		t.Fatal("published while account deletion was active")
	}
	db.Mark(t, "owner", map[string]any{"wipe_status": "cancelled"})
	if _, err := db.Raw.Doc("users/owner/deleted_conversations/conv").Set(t.Context(), map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	check("owner", "part", 404)
	p.Artifacts = true
	check("owner", "part", 404)
	if media.writes.Load() != 0 {
		t.Fatal("published after conversation tombstone")
	}
}

type audioStorage struct {
	t                            *testing.T
	data                         map[string][]byte
	calls, reads, ranged, writes atomic.Int32
	missing, terminal, legacy    atomic.Bool
	onRead, onWrite              atomic.Pointer[func()]
	rollbacks                    atomic.Int32
}

func audioPlayer(t *testing.T, db docstoretest.Bench) (*syncaudio.Player, *audioStorage) {
	t.Helper()
	codec := crypt.New(strings.Repeat("x", 32))
	encrypt := func(b []byte) []byte {
		raw, err := codec.SealAudioChunk("owner", b)
		if err != nil {
			t.Fatal(err)
		}
		return raw
	}
	m := &audioStorage{t: t, data: map[string][]byte{
		"playback/owner/conv/part.mp3": []byte("0123456789"),
		"chunks/owner/conv/1.000.enc":  append(encrypt([]byte{1, 0}), encrypt([]byte{2, 0})...),
		"chunks/owner/conv/1.001.bin":  {3, 0},
	}}
	server := httptest.NewServer(http.HandlerFunc(m.serve))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	fence := pushdowner.Store{Docs: db.Store, Clock: clock.System{}}
	return &syncaudio.Player{Objects: client.Objects, Cache: "demo", Sources: []string{"demo"}, Clock: clock.System{},
		Codec: codec, CheckWrite: fence.CheckWrite, LoadForWrite: fence.LoadForWrite, Sign: func(_ context.Context, key string, ttl time.Duration) (string, error) {
			if ttl != time.Hour {
				t.Errorf("expiry %s", ttl)
			}
			return "https://storage.googleapis.com/demo/" + key, nil
		}}, m
}

func (m *audioStorage) serve(w http.ResponseWriter, r *http.Request) {
	m.calls.Add(1)
	if r.Method == http.MethodDelete {
		if !strings.HasSuffix(r.URL.Path, "/o/merged/owner/conv/part.wav") || r.URL.Query().Get("generation") != "8" || r.URL.Query().Get("ifGenerationMatch") != "8" {
			m.t.Error("rollback without exact owned generation")
		}
		m.rollbacks.Add(1)
		w.WriteHeader(http.StatusNoContent)
		return
	}
	if r.Method == http.MethodPost {
		m.publish(w, r)
		return
	}
	key := strings.SplitN(r.URL.Path, "/o/", 2)
	if len(key) == 1 {
		if r.URL.Query().Get("prefix") != "chunks/owner/conv/" {
			m.t.Error("wrong prefix")
		}
		var items []gcs.Object
		for name, data := range m.data {
			if !m.missing.Load() && strings.HasPrefix(name, "chunks/") {
				object := gcs.Object{Name: name, Size: uint64(len(data)), Generation: 7}
				if m.legacy.Load() && strings.HasSuffix(name, "1.000.enc") {
					object.Metadata = map[string]string{"v2_start": "1.00025", "v2_samples": "2", "v2_sample_rate": "16000"}
				}
				items = append(items, object)
			}
		}
		if err := json.NewEncoder(w).Encode(map[string]any{"items": items}); err != nil {
			m.t.Error(err)
		}
		return
	}
	name := key[1]
	data, ok := m.data[name]
	if strings.HasPrefix(name, "playback/owner/conv/conversation-") {
		data, ok = []byte("mp3"), true
	}
	if m.terminal.Load() {
		data, ok = []byte("chunks_missing"), name == "playback/owner/conv/part.unavailable"
	}
	if !ok || m.missing.Load() {
		http.Error(w, "missing", http.StatusNotFound)
		return
	}
	if r.URL.Query().Get("alt") != "media" {
		if err := json.NewEncoder(w).Encode(gcs.Object{Name: name, Size: uint64(len(data)), Generation: 7}); err != nil {
			m.t.Error(err)
		}
		return
	}
	m.reads.Add(1)
	if f := m.onRead.Load(); f != nil {
		(*f)()
	}
	if r.URL.Query().Get("ifGenerationMatch") != "7" {
		m.t.Error("unfenced object read")
	}
	if v := r.Header.Get("Range"); v != "" {
		m.ranged.Add(1)
		var start, end int
		if _, err := fmt.Sscanf(v, "bytes=%d-%d", &start, &end); err != nil || start < 0 || end < start || end >= len(data) {
			m.t.Errorf("range %q", v)
			http.Error(w, "bad range", http.StatusRequestedRangeNotSatisfiable)
			return
		}
		w.Header().Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", start, end, len(data)))
		w.WriteHeader(http.StatusPartialContent)
		data = data[start : end+1]
	}
	if _, err := w.Write(data); err != nil {
		m.t.Error(err)
	}
}

func (m *audioStorage) publish(w http.ResponseWriter, r *http.Request) {
	m.writes.Add(1)
	_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || r.URL.Query().Get("ifGenerationMatch") != "0" {
		m.t.Error("unconditional create")
		http.Error(w, "bad insert", http.StatusBadRequest)
		return
	}
	parts := multipart.NewReader(r.Body, params["boundary"])
	head, err := parts.NextPart()
	var obj gcs.Object
	if err != nil || json.NewDecoder(head).Decode(&obj) != nil || obj.Name != "merged/owner/conv/part.wav" || obj.Metadata["expires_at"] == "" {
		m.t.Error("bad wav metadata")
		http.Error(w, "bad insert", http.StatusBadRequest)
		return
	}
	content, err := parts.NextPart()
	if err != nil {
		m.t.Error(err)
		return
	}
	data, err := io.ReadAll(content)
	if err != nil || !bytes.HasPrefix(data, []byte("RIFF")) {
		m.t.Error("bad payload")
	}
	if f := m.onWrite.Load(); f != nil {
		(*f)()
	}
	w.Header().Set("Content-Type", "application/json")
	if _, err = io.WriteString(w, `{"generation":"8","size":"`+strconv.Itoa(len(data))+`"}`); err != nil {
		m.t.Error(err)
	}
}

func TestSyncAudioPublicationFence(t *testing.T) {
	for _, target := range []string{"account_deletions/owner", "users/owner/deleted_conversations/conv", "users/owner/conversations/conv", "legal_hold_deletion_gates/owner"} {
		t.Run(target, func(t *testing.T) {
			db := docstoretest.Open(t)
			if _, err := db.Raw.Doc("users/owner/conversations/conv").Set(t.Context(), sampleAudio("unused")); err != nil {
				t.Fatal(err)
			}
			p, media := audioPlayer(t, db)
			onWrite := func() {
				// A malformed gate also fails closed. A bare tombstone blocks by existence.
				if _, err := db.Raw.Doc(target).Set(t.Context(), map[string]any{"deleted": true, "wipe_status": "pending_deletion"}); err != nil {
					t.Error(err)
				}
			}
			media.onWrite.Store(&onWrite)
			h := audioHandlerForTest(t, db, p, &audioGate{})
			w := audioRequest(t, h, "owner", audioCase{Method: http.MethodGet, Path: "part"})
			if w.Code != http.StatusServiceUnavailable || media.writes.Load() != 1 || media.rollbacks.Load() != 1 || bytes.Contains(w.Body.Bytes(), []byte("RIFF")) {
				t.Fatalf("status=%d writes=%d rollbacks=%d", w.Code, media.writes.Load(), media.rollbacks.Load())
			}
		})
	}
}

func TestSyncAudioReadBudget(t *testing.T) {
	db := docstoretest.Open(t)
	doc := db.Raw.Doc("users/owner/conversations/conv")
	if _, err := doc.Set(t.Context(), sampleAudio("unused")); err != nil {
		t.Fatal(err)
	}
	// As in docstore.TestAccountingObservesScopedFirestoreRPCs, use the
	// explicit emulator connection so the SDK installs the read interceptor.
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	var reads atomic.Int64
	store, err := docstore.Open(t.Context(), docstore.Config{Project: strings.Split(doc.Path, "/")[1], Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads.Add(int64(count)) },
		Write:   func(_, _, _ string) { t.Error("playback wrote Firestore") },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if e := store.Close(); e != nil {
			t.Error(e)
		}
	})
	db.Store = store
	p, media := audioPlayer(t, db)
	h := audioHandlerForTest(t, db, p, &audioGate{})
	for _, tc := range []struct {
		method, path string
		want         int64
	}{
		{http.MethodPost, "precache", 9},
		{http.MethodGet, "part", 3},
		{http.MethodGet, "urls", 3},
	} {
		reads.Store(0)
		p.Artifacts = tc.path == "part"
		if tc.path == "urls" {
			media.data["merged/owner/conv/part.wav"] = []byte("cached")
		}
		w := audioRequest(t, h, "owner", audioCase{Method: tc.method, Path: tc.path})
		t.Logf("%s reads=%d", tc.path, reads.Load())
		if w.Code != http.StatusOK || reads.Load() != tc.want || media.rollbacks.Load() != 0 {
			t.Fatalf("%s status=%d reads=%d want=%d rollback=%d", tc.path, w.Code, reads.Load(), tc.want, media.rollbacks.Load())
		}
	}
}
