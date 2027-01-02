package playbackworker

import (
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

type blob struct {
	gen  int64
	data []byte
}
type bucket struct {
	mu   sync.Mutex
	next int64
	rows map[string]blob
	t    *testing.T
}

func (f *bucket) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	_, name, _ := strings.Cut(r.URL.Path, "/o/")
	pre := r.URL.Query().Get("ifGenerationMatch")
	if r.Method == http.MethodPost {
		_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
		if err != nil {
			f.t.Error(err)
			return
		}
		reader := multipart.NewReader(r.Body, params["boundary"])
		head, err := reader.NextPart()
		var meta gcs.Object
		if err != nil || json.NewDecoder(head).Decode(&meta) != nil {
			f.t.Error("bad metadata")
			return
		}
		name = meta.Name
		media, err := reader.NextPart()
		if err != nil {
			f.t.Error(err)
			return
		}
		data, err := io.ReadAll(media)
		if err != nil {
			f.t.Error(err)
			return
		}
		if pre != strconv.FormatInt(f.rows[name].gen, 10) {
			w.WriteHeader(http.StatusPreconditionFailed)
			return
		}
		f.next++
		f.rows[name] = blob{f.next, data}
	}
	item, ok := f.rows[name]
	if !ok {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	if r.Method == http.MethodDelete || r.URL.Query().Get("alt") == "media" {
		if pre != strconv.FormatInt(item.gen, 10) {
			w.WriteHeader(http.StatusPreconditionFailed)
			return
		}
		if r.Method == http.MethodDelete {
			delete(f.rows, name)
			w.WriteHeader(http.StatusNoContent)
			return
		}
		if _, err := w.Write(item.data); err != nil {
			f.t.Error(err)
		}
		return
	}
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(gcs.Object{Name: name, Generation: item.gen, Size: uint64(len(item.data))}); err != nil {
		f.t.Error(err)
	}
}

func TestCreateOnly(t *testing.T) {
	ctx := t.Context()
	f := &bucket{rows: map[string]blob{}, t: t}
	server := httptest.NewServer(f)
	defer server.Close()
	client, err := gcs.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	o := objects{client.Objects}
	j, parseErr := parse(task(t, v2, 0))
	if parseErr != nil {
		t.Fatal(parseErr)
	}
	b := &build{job: j, destination: "test", artifact: "hash", fingerprint: "hash"}
	spans := []pb.Span{{File: "f", Length: 1}}
	c := apitest.CallForTest(t, "")
	allow := func(apix.Call) error { return nil }
	for _, data := range []string{"original", "duplicate"} {
		if err = o.publish(ctx, c, b, []byte(data), spans, allow); err != nil {
			t.Fatal(err)
		}
	}
	got, found, err := o.cached(ctx, b)
	if err != nil || !found || !slices.Equal(got, spans) {
		t.Fatal(got, found, err)
	}
	f.mu.Lock()
	f.next++
	f.rows[b.key()+".manifest.json"] = blob{f.next, []byte(`[{"file_id":"f","len":1}]`)}
	f.mu.Unlock()
	if _, hit, e := o.cached(ctx, b); hit || e != nil {
		t.Fatal("invalid sidecar accepted", e)
	}
	if err = o.publish(ctx, c, b, []byte("rebuilt"), spans, allow); err != nil {
		t.Fatal(err)
	}
	if err = o.mark(ctx, c, b, "source_changed", allow); err != nil {
		t.Fatal(err)
	}
	b.Version = 1
	b.FileID = "file"
	calls := 0
	err = o.publish(ctx, c, b, []byte("private"), nil, func(apix.Call) error {
		calls++
		if calls > 1 {
			return pb.ErrDeleted
		}
		return nil
	})
	if !errors.Is(err, pb.ErrDeleted) {
		t.Fatal(err)
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if len(f.rows) != 3 || string(f.rows["playback/u/c/conversation-hash.mp3"].data) != "original" || string(f.rows["playback/u/c/conversation.unavailable"].data) != "hash:source_changed" {
		t.Fatal(f.rows)
	}
}

func TestPublishReplacesOnlyAnIncompletePair(t *testing.T) {
	ctx := t.Context()
	short := []pb.Span{{File: "a", Length: 1}}
	full := []pb.Span{{File: "a", Length: 1}, {File: "b", Wall: 5, Offset: 1, Length: 1}}
	j, err := parse(task(t, v2, 0))
	if err != nil {
		t.Fatal(err)
	}
	plan := pb.Plan{Parts: []pb.Part{{File: doc{"id": "a"}}, {File: doc{"id": "b"}, Wall: 5}}}
	b := &build{job: j, destination: "test", artifact: "hash", fingerprint: "hash", plan: plan}
	c := apitest.CallForTest(t, "")
	allow := func(apix.Call) error { return nil }
	for _, orphan := range []bool{false, true} {
		f := &bucket{rows: map[string]blob{}, t: t}
		server := httptest.NewServer(f)
		defer server.Close()
		client, err := gcs.NewService(ctx, option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
		if err != nil {
			t.Fatal(err)
		}
		o := objects{client.Objects}
		raw, err := encodeSpans(short)
		if err != nil {
			t.Fatal(err)
		}
		f.next = 2
		f.rows[b.key()+".manifest.json"] = blob{1, raw}
		if !orphan {
			f.rows[b.key()] = blob{2, []byte("short")}
		}
		// Interrupt before the manifest write. The pair must stay uncertified.
		calls := 0
		err = o.publish(ctx, c, b, []byte("full"), full, func(apix.Call) error {
			if calls++; calls > 2 {
				return errRetry
			}
			return nil
		})
		spans, _, readErr := o.cached(ctx, b)
		if !errors.Is(err, errRetry) || readErr != nil || plan.Covers(spans) || string(f.rows[b.key()].data) != "full" {
			t.Fatalf("interrupted replace = %v, spans %v, read %v", err, spans, readErr)
		}
		if err = o.publish(ctx, c, b, []byte("full"), full, allow); err != nil {
			t.Fatal(err)
		}
		if spans, found, readErr := o.cached(ctx, b); readErr != nil || !found || !slices.Equal(spans, full) {
			t.Fatal(spans, found, readErr)
		}
		// A complete rival with other bounds is never overwritten.
		rival := slices.Clone(full)
		rival[1].Length = 2
		if err = o.publish(ctx, c, b, []byte("rival"), rival, allow); !errors.Is(err, errRetry) || string(f.rows[b.key()].data) != "full" {
			t.Fatal("overwrote a complete file", err)
		}
	}
}
