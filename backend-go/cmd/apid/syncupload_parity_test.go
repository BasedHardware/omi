package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

type uploadAnswer struct {
	Readback []storedPoll              `json:"readback"`
	Content  string                    `json:"content"`
	Name     string                    `json:"name"`
	Path     string                    `json:"path"`
	Method   string                    `json:"method"`
	Files    [][2]string               `json:"files"`
	Input    json.RawMessage           `json:"input"`
	Redis    map[string]string         `json:"redis"`
	Request  map[string]string         `json:"request"`
	Docs     map[string]map[string]any `json:"docs"`
	Env      map[string]string         `json:"env"`
	Status   int                       `json:"status"`
	Headers  map[string]string         `json:"headers"`
	Body     any                       `json:"body"`
	Again    any                       `json:"again"`
	Counter  int                       `json:"counter"`
	Changed  map[string]map[string]any `json:"changed"`
	Calls    []struct {
		Capture struct {
			Platform string               `json:"client_platform"`
			Location *session.Geolocation `json:"geolocation"`
			V3       bool                 `json:"v3"`
		} `json:"capture"`
		Keys   []string `json:"chunk_keys"`
		Files  int      `json:"total_files"`
		Lane   string   `json:"lane"`
		Chunks []struct {
			At     float64          `json:"capture_at"`
			Meta   session.Metadata `json:"meta"`
			Route  string           `json:"route"`
			Digest string           `json:"digest"`
		} `json:"chunks"`
	} `json:"calls"`
}

func TestUploadPythonParity(t *testing.T) {
	data, err := os.ReadFile("testdata/syncupload/uploads.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []uploadAnswer
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	if err = decoder.Decode(&cases); err != nil || len(cases) == 0 {
		t.Fatalf("uploads: %v", err)
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) { tc.replay(t) })
		if tc.Name == "python-cold-staged" && len(tc.Readback) != 2 {
			t.Fatal("expected Python Batch poll and probe")
		}
		for _, poll := range tc.Readback {
			poll.Docs = maps.Clone(tc.Docs)
			maps.Copy(poll.Docs, tc.Changed)
			t.Run(poll.Name, func(t *testing.T) { poll.replayAs(t, uploadOwner) })
		}
	}
}

func (tc uploadAnswer) wire(t *testing.T) ([]byte, string) {
	t.Helper()
	if tc.Method == http.MethodPut {
		return tc.Input, "application/json"
	}
	if len(tc.Files) == 0 {
		return nil, ""
	}
	var buf bytes.Buffer
	w := multipart.NewWriter(&buf)
	for _, file := range tc.Files {
		part, err := w.CreateFormFile("files", file[0])
		if err != nil {
			t.Fatal(err)
		}
		b, err := base64.StdEncoding.DecodeString(file[1])
		if err != nil {
			t.Fatal(err)
		}
		if _, err = part.Write(b); err != nil {
			t.Fatal(err)
		}
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	return buf.Bytes(), w.FormDataContentType()
}

func (tc uploadAnswer) replay(t *testing.T) {
	t.Helper()
	if tc.Name == "opus" && opusdec.Version() == "" {
		t.Skip("requires -tags libopus")
	}
	var bill firestoreBill
	f := openUploadOn(t, docstoretest.OpenAccounted(t, bill.accounting()))
	f.b.redis = redistest.Open(t, os.Getenv)
	dir := uploadBucket(t, &f)
	for k, v := range tc.Env {
		t.Setenv(k, v)
	}
	for path, doc := range tc.Docs {
		pollNumbers(t, doc)
		path = strings.ReplaceAll(strings.ReplaceAll(path, "_dev_", "_prod_"), "_ledger_dev/", "_ledger/")
		f.put(t, path, doc)
	}
	const pollKey = "rl:sync_job_poll:" + uploadOwner
	if _, err := f.b.redis.Do(t.Context(), "DEL", pollKey, "users:"+uploadOwner+":platform_write:mobile", "users:"+uploadOwner+":client_device_write:ios_f0123abc"); err != nil {
		t.Fatal(err)
	}
	if tc.Name == "lookup-limit" {
		if _, err := f.b.redis.Do(t.Context(), "SET", pollKey, "40", "EX", "20"); err != nil {
			t.Fatal(err)
		}
	}
	for key, value := range tc.Redis {
		if _, err := f.b.redis.Do(t.Context(), "SET", key, value, "EX", "60"); err != nil {
			t.Fatal(err)
		}
	}
	defer func() {
		for key := range tc.Redis {
			if _, err := f.b.redis.Del(t.Context(), key); err != nil {
				t.Error(err)
			}
		}
	}()
	body, contentType := tc.wire(t)
	sent := 0
	f.waveHook(t, func(r *http.Request) (*http.Response, error) {
		sent++
		var data []byte
		var err error
		if r.Body != nil {
			data, err = io.ReadAll(r.Body)
		}
		if err != nil || !bytes.Equal(body, data) || r.URL.RequestURI() != tc.Path || r.Header.Get("Content-Type") != contentType || r.Header.Get("Authorization") != apitest.Bearer(uploadOwner) {
			t.Errorf("incumbent wire changed: %v", err)
		}
		for k, v := range tc.Request {
			if r.Header.Get(k) != v {
				t.Errorf("forwarded header %s changed", k)
			}
		}
		return tc.upstream(t), nil
	}, f.b.activityHook(ModeRoutes, false))
	send := func() *httptest.ResponseRecorder {
		var out *httptest.ResponseRecorder
		reads, _, writes := bill.measure(func() { out = tc.send(t, &f, body, contentType) })
		t.Logf("%s reads=%d writes=%d", tc.Name, reads, writes)
		if sent > 0 {
			want := 0
			if strings.HasPrefix(tc.Name, "python-mobile-") {
				// The shell records device activity before the upload decision.
				tc.activity(t, &f)
				want = 2
			}
			if writes != want {
				t.Errorf("handoff wrote %d documents, want %d activity writes", writes, want)
			}
		}
		return out
	}
	out := send()
	delegated := strings.HasPrefix(tc.Name, "python-") || tc.Name == "target-missing" || tc.Name == "with-session" || tc.Name == "target-deleted" || tc.Name == "repair-id"
	if delegated && sent == 0 {
		t.Fatal("expected incumbent handoff")
	}
	if sent != 0 {
		tc.compare(t, out)
		if sent != 1 {
			t.Fatalf("handoff failed %d %d", sent, out.Code)
		}
		f.counts(t, 0, 0)
		tc.emptyBucket(t, dir)
		t.Log("delegated before custody")
		if delegated {
			return
		}
		if tc.Status == 202 || tc.Status == 200 {
			t.Fatal("unexpected handoff")
		}
		f.b.mode = 0
		f.bind(t)
		out = tc.send(t, &f, body, contentType)
	}
	tc.compare(t, out)
	tc.state(t, &f, dir)
	if len(tc.Calls) > 0 {
		switch tc.Name {
		case "retry", "retry-target", "external-target", "external-published":
			tc.publish(t, &f)
		case "joined":
			if _, err := f.b.audioPool.Exec(t.Context(), "UPDATE session_chunks SET ready_at='infinity' WHERE uid=$1", uploadOwner); err != nil {
				t.Fatal(err)
			}
		case "external-processing":
			if _, err := f.b.audioPool.Exec(t.Context(), "UPDATE session_chunks SET state='complete',result='{}'::jsonb,result_revision=1 WHERE uid=$1", uploadOwner); err != nil {
				t.Fatal(err)
			}
		}
		again := tc
		if tc.Again != nil {
			again.Body = tc.Again
		}
		again.compare(t, send())
		tc.state(t, &f, dir)
		tc.pollSession(t, &f)
	}
}

func (tc uploadAnswer) send(t *testing.T, f *uploads, body []byte, contentType string) *httptest.ResponseRecorder {
	t.Helper()
	r := httptest.NewRequestWithContext(t.Context(), tc.Method, tc.Path, bytes.NewReader(body))
	if contentType != "" {
		r.Header.Set("Content-Type", contentType)
	}
	if !strings.HasSuffix(tc.Name, "unauthenticated") {
		r.Header.Set("Authorization", apitest.Bearer(uploadOwner))
	}
	for k, v := range tc.Request {
		r.Header.Set(k, v)
	}
	w := httptest.NewRecorder()
	f.handler.ServeHTTP(w, r)
	return w
}

func (tc uploadAnswer) compare(t *testing.T, out *httptest.ResponseRecorder) {
	t.Helper()
	var got any
	if out.Body.Len() != 0 {
		d := json.NewDecoder(bytes.NewReader(out.Body.Bytes()))
		d.UseNumber()
		if err := d.Decode(&got); err != nil {
			t.Fatal(err)
		}
	}
	if out.Code != tc.Status || !samePollJSON(t, got, tc.Body) {
		t.Errorf("got %d %s want %d %v", out.Code, out.Body, tc.Status, tc.Body)
	}
	for _, key := range []string{"content-type", "cache-control", "www-authenticate", "link", "deprecation", "retry-after", "x-omi-wal-receipt", "x-omi-rate-limit-reason", "x-omi-wal-retry", "x-omi-wal-coverage", "x-omi-sync-disabled"} {
		if out.Header().Get(key) != tc.Headers[key] {
			t.Errorf("%s: %q want %q", key, out.Header().Get(key), tc.Headers[key])
		}
	}
}

func (tc uploadAnswer) emptyBucket(t *testing.T, dir string) {
	t.Helper()
	files, err := os.ReadDir(dir)
	if err != nil || len(files) != 0 {
		t.Fatalf("unexpected objects %v %v", files, err)
	}
}

func (tc uploadAnswer) state(t *testing.T, f *uploads, dir string) {
	t.Helper()
	count, _, err := f.b.redis.Get(t.Context(), "rl:sync_job_poll:"+uploadOwner)
	if err != nil || count != fmt.Sprint(tc.Counter) && (count != "" || tc.Counter != 0) {
		t.Errorf("counter %q want %d: %v", count, tc.Counter, err)
	}
	for key, want := range tc.Redis {
		value, _, e := f.b.redis.Get(t.Context(), key)
		if e != nil || value != want {
			t.Errorf("memo: %q want %q: %v", value, want, e)
		}

	}
	tc.activity(t, f)
	for path, want := range tc.Docs {
		path = strings.ReplaceAll(strings.ReplaceAll(path, "_dev_", "_prod_"), "_ledger_dev/", "_ledger/")
		doc, e := f.db.Raw.Doc(path).Get(t.Context())
		if e != nil || !samePollJSON(t, doc.Data(), want) {
			t.Errorf("document changed: %s", path)
		}
	}
	if len(tc.Calls) == 0 {
		f.counts(t, 0, 0)
		tc.emptyBucket(t, dir)
		return
	}
	if len(tc.Calls) != 1 {
		t.Fatal("unexpected admissions")
	}
	call := tc.Calls[0]
	f.counts(t, 1, len(call.Keys))
	var handle, content string
	if err = f.b.audioPool.QueryRow(t.Context(), "SELECT handle,content_id FROM session_external_receipts WHERE uid=$1 AND committed", uploadOwner).Scan(&handle, &content); err != nil {
		t.Fatal(err)
	}
	if content != tc.Content {
		t.Errorf("content id %s want %s", content, tc.Content)
	}
	if !samePollJSON(t, tc.Body, map[string]any{"job_id": handle, "status": "queued", "total_files": call.Files, "total_segments": len(call.Keys), "poll_after_ms": 3000, "lane": call.Lane}) {
		t.Error("receipt differs")
	}
	original := stagedBytes(t, f, dir, string(session.OriginalKey(content, 2)))
	for _, file := range tc.Files {
		data, e := base64.StdEncoding.DecodeString(file[1])
		if e != nil || len(data) > 4 && !bytes.Contains(original, data) {
			t.Errorf("original missing: %v", e)
		}
	}
	for i, key := range call.Keys {
		var meta session.Metadata
		var at float64
		var route, state string
		err = f.b.audioPool.QueryRow(t.Context(), "SELECT metadata,capture_start_s,COALESCE(route,''),state FROM session_chunks WHERE uid=$1 AND chunk_key=$2 AND $3=ANY(upload_ids)", uploadOwner, key, handle).Scan(&meta, &at, &route, &state)
		want := call.Chunks[i]
		want.Meta.ClientPlatform, want.Meta.V3 = call.Capture.Platform, call.Capture.V3
		want.Meta.Geolocation = call.Capture.Location
		if err == nil && state == "silent" && at == want.At && (tc.Name == "silence" || tc.Name == "opus") {
			continue
		}
		if err != nil || at != want.At || route != want.Route || !samePollJSON(t, meta, want.Meta) {
			t.Errorf("chunk: %v %v %s %+v want %v %s %+v", err, at, route, meta, want.At, want.Route, want.Meta)
		}
		if got := fmt.Sprintf("%x", sha256.Sum256(stagedBytes(t, f, dir, key))); got != want.Digest {
			t.Error("WAV differs")
		}
	}
}

func (tc uploadAnswer) activity(t *testing.T, f *uploads) {
	t.Helper()
	for path, want := range tc.Changed {
		snap, err := f.db.Raw.Doc(path).Get(t.Context())
		if err != nil {
			t.Fatal(err)
		}
		got := snap.Data()
		for k, v := range got {
			if stamp, ok := v.(time.Time); ok {
				if age := time.Since(stamp); age < 0 || age > time.Minute {
					t.Errorf("activity timestamp %s: %s", k, stamp)
				}
				// Python freezes the request clock, the production admission hook uses UTC now.
				got[k] = time.Unix(1800000100, 0).UTC().Format("2006-01-02T15:04:05-07:00")
			}
		}
		if !samePollJSON(t, got, want) {
			t.Errorf("activity %s: %v want %v", path, got, want)
		}
	}
}

// Generate large parts while streaming. For excluded sizes the transport
// checks the Python request digest and replays that recorded HTTP response.
func TestUploadPythonLimits(t *testing.T) {
	data, err := os.ReadFile("testdata/syncupload/limits.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		uploadAnswer
		Count  int    `json:"count"`
		Size   int64  `json:"size"`
		Digest string `json:"sha256"`
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) != 5 {
		t.Fatalf("limit fixtures: %v", err)
	}
	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {
			f := openUpload(t)
			const prefix = "--wal\r\nContent-Disposition: form-data; name=\"files\"; filename=\"audio_pcm16_16000_1800000000.bin\"\r\n\r\n"
			const suffix = "--wal--\r\n"
			var parts []io.Reader
			for range tc.Count {
				parts = append(parts, strings.NewReader(prefix), io.LimitReader(zeroAudio{}, tc.Size), strings.NewReader("\r\n"))
			}
			parts = append(parts, strings.NewReader(suffix))
			forwarded := 0
			f.wave(t, func(r *http.Request) (*http.Response, error) {
				forwarded++
				hash := sha256.New()
				n, e := io.Copy(hash, r.Body)
				if e != nil || n != r.ContentLength || fmt.Sprintf("%x", hash.Sum(nil)) != tc.Digest || r.URL.RequestURI() != tc.Path {
					t.Errorf("request changed: %v", e)
				}
				return tc.upstream(t), nil

			})
			req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, tc.Path, io.MultiReader(parts...))
			req.ContentLength = int64(tc.Count)*(int64(len(prefix)+2)+tc.Size) + int64(len(suffix))
			req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
			req.Header.Set("Content-Type", "multipart/form-data; boundary=wal")
			out := httptest.NewRecorder()
			f.handler.ServeHTTP(out, req)
			if (forwarded == 1) != (tc.Name != "files") || forwarded > 1 || f.objects.attempts != 0 {
				t.Fatalf("forwarded %d staged %d", forwarded, f.objects.attempts)
			}
			f.counts(t, 0, 0)
			tc.compare(t, out)
		})
	}
}

func (tc uploadAnswer) upstream(t *testing.T) *http.Response {
	t.Helper()
	wire, e := json.Marshal(tc.Body)
	if e != nil {
		t.Fatal(e)
	}
	response := incumbentReply(tc.Status, string(wire))
	response.Header = make(http.Header)
	for k, v := range tc.Headers {
		response.Header.Set(k, v)
	}
	return response
}

func (tc uploadAnswer) publish(t *testing.T, f *uploads) {
	t.Helper()
	for _, q := range []string{
		"UPDATE sessions SET conversation_id=COALESCE(NULLIF(target_conversation_id,''),session_id),revision=1,flushed=1 WHERE uid=$1",
		"UPDATE session_chunks SET state='complete',result='{}'::jsonb,result_revision=1 WHERE uid=$1",
	} {
		tag, err := f.b.audioPool.Exec(t.Context(), q, uploadOwner)
		if err != nil || tag.RowsAffected() != 1 {
			t.Fatalf("publishing %s %s: %v", tc.Name, tag, err)
		}
	}
}
