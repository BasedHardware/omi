package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// Run the production staging codec against a disk-backed loopback GCS endpoint.
func uploadBucket(t *testing.T, f *uploads) string {
	t.Helper()
	dir := t.TempDir()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var err error
		switch r.Method {
		case http.MethodPost:
			err = storeUploadObject(r, dir)
		case http.MethodGet, http.MethodDelete:
			_, name, _ := strings.Cut(r.URL.Path, "/o/")
			path := uploadObjectPath(dir, name)
			if r.URL.Query().Get("generation") != "7" {
				t.Errorf("unpinned object request")
			}
			if r.Method == http.MethodDelete {
				err = os.Remove(path)
			} else {
				var data []byte
				data, err = os.ReadFile(path)
				if err == nil {
					_, err = w.Write(data)
				}
			}
		default:
			t.Errorf("unexpected storage method %s", r.Method)
		}
		if err != nil {
			t.Error(err)
			http.Error(w, "storage failure", http.StatusBadRequest)
		} else if r.Method == http.MethodPost {
			w.Header().Set("Content-Type", "application/json")
			if _, err = io.WriteString(w, `{"generation":"7"}`); err != nil {
				t.Error(err)
			}
		}
	}))
	t.Cleanup(srv.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(srv.URL+"/storage/v1/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	store := batchobjects.Store{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_prod"}
	f.b.uploadObjects = batchobjects.SessionObjects{Store: store, Codec: crypt.New(f.b.secret)}
	return dir
}

func uploadObjectPath(dir, name string) string {
	return filepath.Join(dir, fmt.Sprintf("%x", sha256.Sum256([]byte(name))))
}

func storeUploadObject(r *http.Request, dir string) error {
	if r.URL.Query().Get("ifGenerationMatch") != "0" {
		return fmt.Errorf("expected create only")
	}
	_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil {
		return err
	}
	parts := multipart.NewReader(r.Body, params["boundary"])
	meta, err := parts.NextPart()
	if err != nil {
		return err
	}
	var obj gcs.Object
	if err = json.NewDecoder(meta).Decode(&obj); err != nil {
		return err
	}
	data, err := parts.NextPart()
	if err != nil {
		return err
	}
	file, err := os.OpenFile(uploadObjectPath(dir, obj.Name), os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	_, err = io.Copy(file, data)
	if closeErr := file.Close(); closeErr != nil {
		return closeErr
	}
	return err
}

func stagedBytes(t *testing.T, f *uploads, dir, key string) []byte {
	t.Helper()
	name := fmt.Sprintf("batch-pipeline/batch_pipeline_prod/session-staging/owners/%x/%s/audio", sha256.Sum256([]byte(uploadOwner)), key)
	sealed, err := os.ReadFile(uploadObjectPath(dir, name))
	if err != nil {
		t.Fatal(err)
	}
	raw, err := crypt.New(f.b.secret).Open(uploadOwner, string(sealed))
	data, ok := bytes.CutPrefix(raw, []byte("audio:"+key+":"))
	if err != nil || !ok {
		t.Fatalf("bad staged bytes: %v", err)
	}
	return data
}
