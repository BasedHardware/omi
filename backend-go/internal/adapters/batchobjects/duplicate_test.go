package batchobjects

import (
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// smallBucket keeps what is written to it. The generation of a copy is how many were written.
type smallBucket struct {
	t       *testing.T
	copies  map[string]string
	written int
	down    string // A method that it does not answer.
}

func (b *smallBucket) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if r.Method == b.down {
		http.Error(w, "bucket", http.StatusServiceUnavailable)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	if r.Method == http.MethodPost {
		_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
		if err != nil {
			b.t.Error(err)
			return
		}
		parts, object := multipart.NewReader(r.Body, params["boundary"]), gcs.Object{}
		about, err := parts.NextPart()
		if err != nil || json.NewDecoder(about).Decode(&object) != nil {
			b.t.Errorf("upload: %v", err)
			return
		}
		media, err := parts.NextPart()
		if err != nil {
			b.t.Error(err)
			return
		}
		raw, err := io.ReadAll(media)
		if err != nil {
			b.t.Error(err)
		}
		b.written++
		b.copies[object.Name] = string(raw)
	}
	name, err := url.PathUnescape(r.URL.EscapedPath()[strings.LastIndex(r.URL.EscapedPath(), "/")+1:])
	if err != nil {
		b.t.Error(err)
	}
	stored, ok := b.copies[name]
	switch {
	case r.Method == http.MethodPost:
		stored = fmt.Sprintf(`{"generation":"%d"}`, b.written)
	case !ok:
		http.Error(w, "missing", http.StatusNotFound)
		return
	case r.URL.Query().Get("alt") != "media":
		stored = `{"generation":"7"}`
	}
	if _, err := io.WriteString(w, stored); err != nil {
		b.t.Error(err)
	}
}

// The copy under another name is one that this name opens. It is made once, and audio that is gone has none.
func TestDuplicateGivesTheAudioAnotherName(t *testing.T) {
	bucket := &smallBucket{t: t, copies: map[string]string{}}
	server := httptest.NewServer(bucket)
	defer server.Close()
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev", Codec: crypt.New(strings.Repeat("a", 32))}
	a, from, to := queuetest.Admitting(t, "owner"), session.OriginalKey("content", 1), session.OriginalKey("hidden", 1)
	staged, err := store.Stage(t.Context(), a, from, []byte("sound"))
	if err != nil {
		t.Fatal(err)
	}
	keys := map[session.IdempotencyKey]session.IdempotencyKey{from: to}
	duplicate := func(chunks ...session.Chunk) ([]session.ObjectRef, error) {
		return store.Duplicate(t.Context(), a, chunks, func(c session.Chunk) session.IdempotencyKey { return keys[c.Key] })
	}
	sound := session.Chunk{Key: from, Object: staged}
	for _, method := range []string{http.MethodGet, http.MethodPost} {
		bucket.down = method
		if made, downErr := duplicate(sound); !errors.Is(downErr, ErrStorageCall) {
			t.Fatalf("a bucket that does not answer a %s: %+v %v", method, made, downErr)
		}
	}
	bucket.down = ""
	// A chunk without audio, and one whose reference is another chunk's, have no copy. The others do.
	made, err := duplicate(session.Chunk{Key: from}, sound, session.Chunk{Key: to, Object: staged})
	if err != nil || len(made) != 3 || made[1].Generation != 2 || made[0] != (session.ObjectRef{}) || made[2] != (session.ObjectRef{}) {
		t.Fatalf("%+v %v", made, err)
	}
	if opened, openErr := store.Open(t.Context(), a, to, made[1]); openErr != nil || string(opened) != "sound" {
		t.Fatalf("%q %v", opened, openErr)
	}
	if again, againErr := duplicate(sound); againErr != nil || again[0].URI != made[1].URI || again[0].Generation != 7 || bucket.written != 2 {
		t.Fatalf("made again: %+v %v, %d written", again, againErr, bucket.written)
	}
	clear(bucket.copies)
	if gone, goneErr := duplicate(sound); goneErr != nil || gone[0] != (session.ObjectRef{}) {
		t.Fatalf("%+v %v", gone, goneErr)
	}
}
