package main

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

type archiveFixture struct {
	Name     string            `json:"name"`
	Data     []byte            `json:"data"`
	Metadata map[string]string `json:"metadata"`
	CRC      string            `json:"crc32c"`
}

func (f *archiveFixture) verifier(t *testing.T) func(context.Context, map[string]any) error {
	t.Helper()
	if f == nil {
		return nil
	}
	if opusdec.Version() == "" {
		t.Skip("requires -tags libopus")
	}
	path := filepath.Join(t.TempDir(), "wal")
	if err := os.WriteFile(path, f.Data, 0600); err != nil {
		t.Fatal(err)
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || !strings.HasSuffix(r.URL.Path, "/b/archive/o/"+f.Name) {
			t.Error("unexpected archive request")
		}
		q := r.URL.Query()
		if q.Get("alt") == "media" {
			if q.Get("generation") != "7" || q.Get("ifGenerationMatch") != "7" {
				t.Error("unpinned archive request")
			}
			http.ServeFile(w, r, path)
			return
		}
		if q.Get("generation") != "" {
			t.Error("expected live metadata")
		}
		w.Header().Set("Content-Type", "application/json")
		if err := json.NewEncoder(w).Encode(gcs.Object{Bucket: "archive", Name: f.Name, Size: uint64(len(f.Data)), Generation: 7, Crc32c: f.CRC, Metadata: f.Metadata}); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(func() {
		srv.Close()
		got, err := os.ReadFile(path)
		if err != nil || !bytes.Equal(got, f.Data) {
			t.Error("archive changed")
		}
	})
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(srv.URL+"/storage/v1/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	return func(ctx context.Context, row map[string]any) error {
		return verifyArchive(ctx, client.Objects, crypt.New(strings.Repeat("a", 32)), row)
	}
}
