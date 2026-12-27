package workerdclient

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestSessionObjectBinding(t *testing.T) {
	key, secret := strings.Repeat("a", 64), strings.Repeat("k", 32)
	codec := crypt.New(secret)
	audio := bytes.Repeat([]byte{7}, 46)
	sealed, sealErr := codec.Seal("owner", append([]byte("audio:"+key+":"), audio...))
	if sealErr != nil {
		t.Fatal(sealErr)
	}
	var prefix string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		if r.Method == http.MethodGet {
			if q.Get("generation") != "42" || q.Get("ifGenerationMatch") != "42" || !strings.HasSuffix(r.URL.Path, prefix+"audio") {
				t.Error("generation or path not pinned")
			}
			if _, err := fmt.Fprint(w, sealed); err != nil {
				t.Error(err)
			}
			return
		}
		if r.Method != http.MethodPost || q.Get("ifGenerationMatch") != "0" {
			t.Error("expected create-only result")
		}
		_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
		if err != nil {
			t.Error(err)
			return
		}
		reader := multipart.NewReader(r.Body, params["boundary"])
		meta, err := reader.NextPart()
		if err != nil {
			t.Error(err)
			return
		}
		var obj gcs.Object
		if json.NewDecoder(meta).Decode(&obj) != nil || !strings.HasPrefix(obj.Name, prefix+"results/") || len(obj.Name) != len(prefix+"results/")+32 {
			t.Error("bad result location")
		}
		media, err := reader.NextPart()
		if err != nil {
			t.Error(err)
			return
		}
		data, err := io.ReadAll(media)
		if err != nil {
			t.Error(err)
			return
		}
		plain, err := codec.Open("owner", string(data))
		if err != nil || string(plain) != "result:"+key+":{}" {
			t.Error("result not bound")
		}
		w.Header().Set("Content-Type", "application/json")
		if _, err = fmt.Fprint(w, `{"generation":"57"}`); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	svc, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	objects, err := NewSessionObjects(svc.Objects, "bucket", "dev", secret)
	if err != nil {
		t.Fatal(err)
	}
	prefix, err = objects.prefix("owner", key)
	if err != nil {
		t.Fatal(err)
	}
	ref := Object{"gs://bucket/" + prefix + "audio", 42}
	got, err := objects.Fetch(t.Context(), "owner", key, ref, 46)
	if err != nil || !bytes.Equal(got, audio) {
		t.Fatal("bound fetch", err)
	}
	if _, err = objects.Fetch(t.Context(), "other", key, ref, 46); err == nil {
		t.Fatal("cross-owner fetch")
	}
	if _, err = objects.Fetch(t.Context(), "owner", key, ref, 48); err == nil {
		t.Fatal("wrong size")
	}
	result, err := objects.Stage(t.Context(), "owner", key, []byte("{}"))
	if err != nil || result.Generation != 57 || !strings.HasPrefix(result.URI, "gs://bucket/"+prefix+"results/") {
		t.Fatal("staging", err)
	}
}
