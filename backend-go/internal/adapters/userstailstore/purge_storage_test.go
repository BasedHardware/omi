package userstailstore

import (
	"context"
	"encoding/json"
	"errors"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type archiveTransport struct {
	http.RoundTripper
	before func()
}

func (t archiveTransport) RoundTrip(req *http.Request) (*http.Response, error) {
	if req.Method == http.MethodGet {
		t.before()
	}
	return t.RoundTripper.RoundTrip(req)
}

const objectTime int64 = 1704067200000000000

func localArchive(t *testing.T, c purgeCase, root string, r *BatchPurger, b docstoretest.Bench, before func()) {
	t.Helper()
	chunks := strings.HasPrefix(c.Name, "versions_")
	if chunks {
		r.DeleteChunks = nil
	}
	var mu sync.Mutex
	deletes := [][]any{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		q := req.URL.Query()
		switch req.Method {
		case http.MethodGet:
			if q.Get("versions") != "true" || !chunks && q.Get("maxResults") != "10" {
				t.Errorf("bad listing %s", req.URL)
			}
			var page gcs.Objects
			err := fs.WalkDir(os.DirFS(root), ".", func(name string, d fs.DirEntry, err error) error {
				if err != nil {
					return err
				}
				if !d.IsDir() && strings.HasPrefix(name, q.Get("prefix")) {
					page.Items = append(page.Items, &gcs.Object{Name: name, Generation: objectTime, Metageneration: 1})
				}
				return nil
			})
			if err != nil {
				t.Error(err)
			}
			if err = json.NewEncoder(w).Encode(page); err != nil {
				t.Error(err)
			}
		case http.MethodDelete:
			_, name, ok := strings.Cut(req.URL.Path, "/b/demo-private/o/")
			if !ok || !fs.ValidPath(name) || q.Get("generation") != q.Get("ifGenerationMatch") {
				t.Error("bad object reference")
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			var generation any
			if raw := q.Get("generation"); raw != "" {
				n, err := strconv.ParseInt(raw, 10, 64)
				if err != nil {
					t.Error(err)
				}
				generation = n
			}
			if chunks {
				if q.Get("ifMetagenerationMatch") != "1" {
					t.Error("missing metageneration")
				}
				deletes = append(deletes, []any{name, generation, 1})
				if strings.HasSuffix(name, "/1") && versionFailure(t, w, c.Name, filepath.Join(root, name), len(deletes)) {
					return
				}
			} else {
				deletes = append(deletes, []any{name, generation})
			}
			if c.Name == "object_uncertain" || c.Name == "object_resolved" && len(deletes) == 1 {
				panic(http.ErrAbortHandler)
			}
			if generation != nil && generation != objectTime {
				w.WriteHeader(http.StatusPreconditionFailed)
				return
			}
			err := os.Remove(filepath.Join(root, name))
			if errors.Is(err, os.ErrNotExist) {
				w.WriteHeader(http.StatusNotFound)
				return
			}
			if err != nil {
				t.Error(err)
			}
			if chunks && len(deletes) == 1 {
				changeChunk(t, req.Context(), b, c.Name, root)
			}
			if c.Name == "object_insert" && len(deletes) == 1 {
				if err = os.WriteFile(filepath.Join(root, "record-wal/uid-test-purge/c/new"), []byte("fixture"), 0600); err != nil {
					t.Error(err)
				}
			}
			w.WriteHeader(http.StatusNoContent)
		default:
			t.Error("unexpected request")
		}
	}))
	t.Cleanup(func() {
		server.Close()
		if c.Deletes != nil {
			comparePurge(t, "storage deletes", deletes, c.Deletes)
		}
	})
	client := server.Client()
	client.Transport = archiveTransport{client.Transport, before}
	service, err := gcs.NewService(t.Context(), option.WithHTTPClient(client), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	r.Objects = service.Objects
	r.Archives = []string{"demo-private"}
	r.Buckets = []string{"demo-private"}
}

func changeChunk(t *testing.T, ctx context.Context, b docstoretest.Bench, name, root string) {
	t.Helper()
	switch name {
	case "versions_late":
		if err := os.WriteFile(filepath.Join(root, "chunks/uid-test-purge/c/late"), []byte("late"), 0600); err != nil {
			t.Error(err)
		}
	case "versions_rearm":
		ref := b.Raw.Doc("session_audio_purge_jobs/task")
		snapshot, err := ref.Get(ctx)
		if err != nil {
			t.Error(err)
			return
		}
		row := snapshot.Data()
		row["conversation_ids"] = []string{"c", "new"}
		if _, err = ref.Set(ctx, row); err != nil {
			t.Error(err)
		}
	}
}

func localNotices(t *testing.T, c purgeCase, r *BatchPurger) func([]doc) {
	t.Helper()
	if !strings.HasPrefix(c.Name, "notice_") {
		return func([]doc) {}
	}
	var mu sync.Mutex
	calls := []doc{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		if req.Method != http.MethodPost || req.URL.Path != "/internal/batch/privacy/conversation-delete" || req.Header.Get("Authorization") != "Bearer parity" || req.Header.Get("Content-Type") != "application/json" {
			t.Error("unexpected workerd request")
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		var body doc
		if err := json.NewDecoder(req.Body).Decode(&body); err != nil {
			t.Error(err)
		}
		calls = append(calls, body)
		switch {
		case c.Name == "notice_retry" && len(calls) == 1, c.Name == "notice_partial" && len(calls) == 2:
			w.WriteHeader(http.StatusServiceUnavailable)
		case c.Name == "notice_wrong_success":
			w.WriteHeader(http.StatusOK)
		case c.Name == "notice_redirect":
			w.Header().Set("Location", "/other")
			w.WriteHeader(http.StatusTemporaryRedirect)
		default:
			w.WriteHeader(http.StatusNoContent)
		}
	}))
	t.Cleanup(server.Close)
	r.Notify = ConversationNotice(server.URL, func(context.Context) (string, error) { return "parity", nil })
	return func(want []doc) {
		mu.Lock()
		defer mu.Unlock()
		comparePurge(t, "notices", calls, want)
	}
}

func versionFailure(t *testing.T, w http.ResponseWriter, scenario, path string, attempt int) bool {
	t.Helper()
	var code int
	var reason string
	if attempt == 1 && (scenario == "versions_lost" || scenario == "versions_gone") {
		if err := os.Remove(path); err != nil {
			t.Error(err)
		}
	}
	switch {
	case attempt == 1 && (scenario == "versions_retry" || scenario == "versions_lost" || scenario == "versions_uncertain"):
		code = http.StatusServiceUnavailable
	case attempt == 1 && scenario == "versions_quota":
		code = http.StatusTooManyRequests
	case scenario == "versions_gone" || scenario == "versions_lost":
		code, reason = http.StatusNotFound, "notFound"
	case scenario == "versions_changed":
		code, reason = http.StatusPreconditionFailed, "conditionNotMet"
	case scenario == "versions_hold":
		code, reason = http.StatusForbidden, "objectUnderActiveHold"
	case scenario == "versions_refused" || scenario == "versions_uncertain":
		code, reason = http.StatusForbidden, "forbidden"
	default:
		return false
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	if err := json.NewEncoder(w).Encode(doc{"error": doc{"code": code, "message": "conflict", "errors": []doc{{"reason": reason}}}}); err != nil {
		t.Error(err)
	}
	return true
}
