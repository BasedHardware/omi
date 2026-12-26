package batchobjects

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestWaitingObjectPolicy(t *testing.T) {
	for name, tc := range map[string]struct {
		body        string
		status      int
		allow, fail bool
	}{
		"ordinary":         {body: `{"generation":"42"}`, allow: true},
		"preserved":        {body: `{"generation":"42","temporaryHold":true,"metadata":{"mux-held-audio":"chief-20261223"}}`, allow: true},
		"unmarked":         {body: `{"generation":"42","temporaryHold":true}`},
		"other":            {body: `{"generation":"42","temporaryHold":true,"metadata":{"mux-held-audio":"other"}}`},
		"event":            {body: `{"generation":"42","temporaryHold":true,"eventBasedHold":true,"metadata":{"mux-held-audio":"chief-20261223"}}`},
		"legal":            {body: `{"generation":"42","temporaryHold":true,"metadata":{"mux-held-audio":"chief-20261223","legal_hold_owner":"support_legal_hold"}}`},
		"quarantine":       {body: `{"generation":"42","metadata":{"mux-keep":"pre-pairing"}}`},
		"gone":             {status: 404},
		"failure":          {status: 503, fail: true},
		"wrong generation": {body: `{"generation":"43"}`, fail: true},
		"incomplete":       {body: `{}`, fail: true},
	} {
		t.Run(name, func(t *testing.T) {
			var reads atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				reads.Add(1)
				q := r.URL.Query()
				if r.Method != http.MethodGet || q.Get("generation") != "42" || q.Get("alt") == "media" {
					t.Errorf("wrong lookup %s", r.URL)
				}
				for _, field := range []string{"generation", "temporaryHold", "eventBasedHold", "metadata"} {
					if !strings.Contains(q.Get("fields"), field) {
						t.Errorf("missing %s", field)
					}
				}
				if tc.status != 0 {
					http.Error(w, "fixture", tc.status)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				if _, err := fmt.Fprint(w, tc.body); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			var store SessionObjects
			store.Objects, store.Bucket, store.Namespace = client.Objects, "fixture", "batch_pipeline_dev"
			key := session.OriginalKey("content", 1)
			c := session.Chunk{Key: key, Object: session.ObjectRef{URI: "gs://fixture/" + store.prefix("owner", key) + "audio", Generation: 42}}
			out, err := store.Processable(t.Context(), queuetest.Admitting(t, "owner"), []session.Chunk{c})
			if (err != nil) != tc.fail || len(out) != 1 || out[0] != tc.allow || reads.Load() != 1 {
				t.Fatalf("allow %v, error %v, reads %d", out, err, reads.Load())
			}
			if _, err = store.Processable(t.Context(), queuetest.Admitting(t, "neighbor"), []session.Chunk{c}); err == nil || reads.Load() != 1 {
				t.Fatal("foreign reference accepted")
			}
		})
	}
}
