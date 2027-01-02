package batchobjects

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRetryReusableNeedsRemainingLifetime(t *testing.T) {
	now := time.Date(2027, 1, 2, 12, 0, 0, 0, time.UTC)
	at := func(age time.Duration) string {
		return `{"generation":"42","timeCreated":"` + now.Add(-age).Format(time.RFC3339Nano) + `"`
	}
	for name, tc := range map[string]struct {
		code      int
		body      string
		want      bool
		wantError bool
	}{
		"fresh":                  {body: at(time.Minute) + `}`, want: true},
		"fractional seconds":     {body: at(1500*time.Millisecond) + `}`, want: true},
		"at the limit":           {body: at(time.Hour) + `}`, want: true},
		"past the limit":         {body: at(time.Hour+time.Second) + `}`},
		"old":                    {body: at(6*24*time.Hour) + `}`},
		"small clock skew":       {body: at(-5*time.Minute) + `}`, want: true},
		"far in the future":      {body: at(-6*time.Minute) + `}`},
		"old, temporary hold":    {body: at(6*24*time.Hour) + `,"temporaryHold":true}`, want: true},
		"old, event-based hold":  {body: at(6*24*time.Hour) + `,"eventBasedHold":true}`, want: true},
		"no time":                {body: `{"generation":"42"}`, wantError: true},
		"invalid time":           {body: `{"generation":"42","timeCreated":"yesterday"}`, wantError: true},
		"another generation":     {body: strings.Replace(at(time.Minute), "42", "43", 1) + `}`},
		"another one, held":      {body: `{"generation":"43","temporaryHold":true}`},
		"gone":                   {code: http.StatusNotFound, wantError: true},
		"replaced":               {code: http.StatusPreconditionFailed, wantError: true},
		"storage does not reply": {code: http.StatusForbidden, wantError: true},
	} {
		t.Run(name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				q := r.URL.Query()
				if r.Method != http.MethodGet || q.Get("generation") != "42" || q.Get("ifGenerationMatch") != "42" {
					t.Errorf("unpinned %s %s", r.Method, r.URL)
				}
				if tc.code != 0 {
					http.Error(w, "refused", tc.code)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				if _, err := io.WriteString(w, tc.body); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev", Codec: crypt.New(strings.Repeat("a", 32))}
			a := queuetest.Admitting(t, "owner")
			key := session.OriginalKey("content", 1)
			ref := session.ObjectRef{URI: "gs://fixture/" + store.audioName(a, key), Generation: 42}
			got, err := store.RetryReusable(t.Context(), a, key, ref, now, time.Hour)
			if got != tc.want || (err != nil) != tc.wantError {
				t.Fatalf("RetryReusable() = %v, %v", got, err)
			}
		})
	}
}
