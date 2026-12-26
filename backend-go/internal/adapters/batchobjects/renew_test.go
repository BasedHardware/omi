package batchobjects

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRenewCopiesOnlyTheRecordedGeneration(t *testing.T) {
	for name, tc := range map[string]struct {
		object string   // what the bucket holds, empty for nothing
		status int      // the look-up's failure
		steps  []string // the bucket's answers to the rewrite calls
		want   int64
		copied bool
		err    error
	}{
		"the recorded copy": {object: `"generation":"41"`, steps: []string{`{"done":true,"resource":{"generation":"99"}}`}, want: 99, copied: true},
		"a rewrite in steps": {object: `"generation":"41"`, steps: []string{`{"rewriteToken":"a"}`, `{"rewriteToken":"b"}`,
			`{"done":true,"resource":{"generation":"99"}}`}, want: 99, copied: true},
		"a rewrite that does not go on": {object: `"generation":"41"`, steps: []string{`{"rewriteToken":"a"}`, `{"rewriteToken":"a"}`}, err: ErrStorageCall},
		"a rewrite without a result":    {object: `"generation":"41"`, steps: []string{`{"done":true}`}, err: ErrStorageCall},
		"a refused rewrite":             {object: `"generation":"41"`, steps: []string{""}, err: ErrStorageCall},
		"renewed and not recorded":      {object: `"generation":"57","metadata":{"renewed_from":"41"}`, want: 57},
		"renewed from another copy":     {object: `"generation":"57","metadata":{"renewed_from":"40"}`, err: session.ErrCopyGone},
		"another upload":                {object: `"generation":"57"`, err: session.ErrCopyGone},
		"removed":                       {status: http.StatusNotFound, err: session.ErrCopyGone},
		"unreadable":                    {status: http.StatusForbidden, err: ErrStorageCall},
		"under a hold":                  {object: `"generation":"41","temporaryHold":true`, err: ErrUnderHold},
		"under an event-based hold":     {object: `"generation":"41","eventBasedHold":true`, err: ErrUnderHold},
		"renewed and then held":         {object: `"generation":"57","temporaryHold":true,"metadata":{"renewed_from":"41"}`, want: 57},
	} {
		t.Run(name, func(t *testing.T) {
			calls, token := 0, ""
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Content-Type", "application/json")
				if r.Method == http.MethodGet {
					if tc.status != 0 {
						http.Error(w, "no", tc.status)
						return
					}
					send(t, w, fmt.Sprintf(`{"contentType":"application/octet-stream","storageClass":"STANDARD",%s}`, tc.object))
					return
				}
				q := r.URL.Query()
				source, target, _ := strings.Cut(strings.TrimPrefix(r.URL.Path, "/storage/v1"), "/rewriteTo")
				if source != target || q.Get("ifGenerationMatch") != "41" || q.Get("ifSourceGenerationMatch") != "41" || q.Get("sourceGeneration") != "41" || q.Get("rewriteToken") != token {
					t.Errorf("rewrite %s", r.URL)
				}
				var body gcs.Object
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil || body.Metadata["renewed_from"] != "41" || body.ContentType != "application/octet-stream" || body.StorageClass != "STANDARD" {
					t.Errorf("rewrite sends %+v %v", body, err)
				}
				step := tc.steps[calls]
				calls++
				if step == "" {
					http.Error(w, "generation", http.StatusPreconditionFailed)
					return
				}
				token = map[string]string{`{"rewriteToken":"a"}`: "a", `{"rewriteToken":"b"}`: "b"}[step]
				send(t, w, step)
			}))
			defer server.Close()
			client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev", Codec: crypt.New(strings.Repeat("a", 32))}
			key := session.OriginalKey("content", 1)
			ref := session.ObjectRef{URI: "gs://fixture/" + store.prefix("owner", key) + "audio", Generation: 41}
			fresh, copied, err := store.Renew(t.Context(), queuetest.Admitting(t, "owner"), key, ref)
			if fresh.Generation != tc.want || copied != tc.copied || !errors.Is(err, tc.err) || calls != len(tc.steps) || (err == nil && fresh.URI != ref.URI) {
				t.Fatalf("%+v %t %v after %d calls", fresh, copied, err, calls)
			}
			// A reference outside the owner's own copies is never renewed.
			if _, _, err := store.Renew(t.Context(), queuetest.Admitting(t, "stranger"), key, ref); !errors.Is(err, ErrObjectRef) {
				t.Fatalf("a stranger's copy: %v", err)
			}
		})
	}
}

func send(t *testing.T, w http.ResponseWriter, body string) {
	t.Helper()
	if _, err := w.Write([]byte(body)); err != nil {
		t.Error(err)
	}
}
