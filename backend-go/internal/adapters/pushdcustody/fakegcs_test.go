package pushdcustody

import (
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
)

// fakeGCS is the slice of the GCS JSON API the writer uses: multipart insert with
// ifGenerationMatch, get, and delete with ifGenerationMatch. Each create gets a new
// generation, as GCS does.
type fakeGCS struct {
	t          *testing.T
	mu         sync.Mutex
	objects    map[string]stored
	generation int64
	inserts    int
	deletes    []string
	failInsert int
}

type stored struct {
	data       []byte
	metadata   map[string]string
	generation int64
}

func newFakeGCS(t *testing.T) (*fakeGCS, *gcs.ObjectsService) {
	t.Helper()
	f := &fakeGCS{t: t, objects: map[string]stored{}, generation: 1733800000000000}
	server := httptest.NewServer(http.HandlerFunc(f.serve))
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	return f, client.Objects
}

func (f *fakeGCS) serve(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	path := r.URL.EscapedPath()
	switch {
	case r.Method == http.MethodPost && strings.HasSuffix(path, "/o"):
		f.insert(w, r)
	case r.Method == http.MethodGet || r.Method == http.MethodDelete:
		_, escaped, ok := strings.Cut(path, "/o/")
		name, err := url.PathUnescape(escaped)
		if !ok || err != nil {
			f.fail(w, http.StatusBadRequest)
			return
		}
		f.object(w, r, name)
	default:
		f.fail(w, http.StatusNotImplemented)
	}
}

func (f *fakeGCS) insert(w http.ResponseWriter, r *http.Request) {
	f.inserts++
	if f.failInsert != 0 {
		f.fail(w, f.failInsert)
		return
	}
	_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil {
		f.fail(w, http.StatusBadRequest)
		return
	}
	parts := multipart.NewReader(r.Body, params["boundary"])
	var meta gcs.Object
	head, err := parts.NextPart()
	if err != nil || json.NewDecoder(head).Decode(&meta) != nil {
		f.fail(w, http.StatusBadRequest)
		return
	}
	media, err := parts.NextPart()
	if err != nil {
		f.fail(w, http.StatusBadRequest)
		return
	}
	data, err := io.ReadAll(media)
	if err != nil {
		f.fail(w, http.StatusBadRequest)
		return
	}
	if _, exists := f.objects[meta.Name]; exists && r.URL.Query().Get("ifGenerationMatch") == "0" {
		f.fail(w, http.StatusPreconditionFailed)
		return
	}
	f.generation++
	f.objects[meta.Name] = stored{data: data, metadata: meta.Metadata, generation: f.generation}
	f.reply(w, meta.Name)
}

func (f *fakeGCS) object(w http.ResponseWriter, r *http.Request, name string) {
	obj, ok := f.objects[name]
	if !ok {
		f.fail(w, http.StatusNotFound)
		return
	}
	if r.Method == http.MethodGet {
		f.reply(w, name)
		return
	}
	if want := r.URL.Query().Get("ifGenerationMatch"); want != strconv.FormatInt(obj.generation, 10) {
		f.fail(w, http.StatusPreconditionFailed)
		return
	}
	delete(f.objects, name)
	f.deletes = append(f.deletes, name)
	w.WriteHeader(http.StatusNoContent)
}

func (f *fakeGCS) reply(w http.ResponseWriter, name string) {
	obj := f.objects[name]
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(gcs.Object{
		Name: name, Metadata: obj.metadata, Generation: obj.generation, Size: uint64(len(obj.data)),
	}); err != nil {
		f.t.Error(err)
	}
}

func (f *fakeGCS) fail(w http.ResponseWriter, code int) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	if _, err := fmt.Fprintf(w, `{"error":{"code":%d,"message":"fake failure for object raw-live/secret-uid"}}`, code); err != nil {
		f.t.Error(err)
	}
}

func (f *fakeGCS) get(name string) (stored, bool) {
	f.mu.Lock()
	defer f.mu.Unlock()
	obj, ok := f.objects[name]
	return obj, ok
}

func (f *fakeGCS) counts() (int, int, int) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.inserts, len(f.deletes), len(f.objects)
}
