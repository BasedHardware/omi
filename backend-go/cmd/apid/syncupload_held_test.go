package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io/fs"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/heldwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestHeldAudioOffline(t *testing.T) {
	err := filepath.WalkDir("../../deploy/apid", func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		data, err := os.ReadFile(path)
		if bytes.Contains(data, []byte("synchttp-held-commit")) || bytes.Contains(data, []byte("POST "+synchttp.HeldPath+"/commit")) || bytes.Contains(data, []byte("synchttp-held-audio")) || bytes.Contains(data, []byte("GET "+synchttp.HeldPath+"/{segment_id}/audio")) {
			t.Errorf("unexpected selection in %s", path)
		}
		return err
	})
	if err != nil {
		t.Fatal(err)
	}
}

func (tc storedPoll) heldAudio(t *testing.T, b *batch) apix.Unit {
	t.Helper()
	dir := t.TempDir()
	path := filepath.Join(dir, "sealed")
	if err := os.WriteFile(path, tc.Sealed, 0600); err != nil {
		t.Fatal(err)
	}
	if (strings.HasPrefix(tc.Name, "wav-source-opus") || strings.HasPrefix(tc.Name, "wav-source-chunk")) && opusdec.Version() == "" {
		t.Skip("requires -tags libopus")
	}
	if tc.Object != nil {
		t.Setenv("BUCKET_PRIVATE_CLOUD_SYNC", "omi-private-cloud-sync")
		if err := os.WriteFile(filepath.Join(dir, "source"), tc.Object.Data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	var reads atomic.Int32
	var sources atomic.Int32
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		_, name, _ := strings.Cut(r.URL.Path, "/o/")
		if tc.Object != nil && tc.Object.Name == name {
			sources.Add(1)
			tc.serveSource(t, w, r, filepath.Join(dir, "source"))
			return
		}
		uri := "gs://fixture/" + name + "#7"
		if r.Method != http.MethodGet || q.Get("generation") != "7" || q.Get("ifGenerationMatch") != "7" || tc.Docs["batch_pipeline_dev_jobs/a"]["audio_uri"] != uri {
			t.Error("unexpected storage operation")
		}
		reads.Add(1)
		if q.Get("alt") == "media" {
			http.ServeFile(w, r, path)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		if _, err := fmt.Fprintf(w, `{"size":"%d","generation":"7"}`, len(tc.Sealed)); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(func() {
		srv.Close()
		want := int32(0)
		if tc.WAV != nil || tc.Name == "wav-corrupt" || tc.Object != nil {
			want = 2
		}
		if reads.Load() != want {
			t.Errorf("storage requests %d, want %d", reads.Load(), want)
		}
		if tc.Object != nil {
			data, err := os.ReadFile(filepath.Join(dir, "source"))
			if err != nil || !bytes.Equal(data, tc.Object.Data) {
				t.Error("source changed")
			}
			if tc.Status == 200 && sources.Load() != 2 {
				t.Errorf("source requests %d", sources.Load())
			}
		}
		data, err := os.ReadFile(path)
		if err != nil || !bytes.Equal(data, tc.Sealed) {
			t.Error("staged audio changed")
		}
	})
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(srv.URL+"/storage/v1/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	reader := heldwire.NewReader(b.docs, func() (*gcs.ObjectsService, error) { return client.Objects, nil }, crypt.New(strings.Repeat("a", 32)), "fixture", "batch_pipeline_dev")
	return synchttp.HeldAudio("dev", reader)
}

func (tc storedPoll) serveSource(t *testing.T, w http.ResponseWriter, r *http.Request, path string) {
	t.Helper()
	q := r.URL.Query()
	if tc.Name == "wav-source-bad-source" && q.Get("generation") == "9" {
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodGet || !strings.Contains(r.URL.Path, "/b/omi-private-cloud-sync/o/") || q.Get("generation") != "8" || q.Get("ifGenerationMatch") != "8" {
		t.Error("unexpected retained request")
	}
	if q.Get("alt") == "media" {
		if q.Get("ifMetagenerationMatch") != "1" {
			t.Error("unpinned metadata")
		}
		http.ServeFile(w, r, path)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	if err := json.NewEncoder(w).Encode(gcs.Object{Generation: 8, Metageneration: 1, Size: uint64(len(tc.Object.Data)), Metadata: tc.Object.Metadata}); err != nil {
		t.Error(err)
	}
}
