package batchobjects

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestRestageReplacesOnlyTheEndedCopy(t *testing.T) {
	for name, tc := range map[string]struct {
		current   int64 // the copy under the name, zero for none
		raced     int64 // the copy another upload writes after the lookup
		lookup    int   // the lookup's failure
		held      bool  // the current copy is under a hold
		want      int64
		precond   string
		wantError bool
	}{
		"ended copy":                    {current: 41, want: 99, precond: "41"},
		"ended copy under a hold":       {current: 41, held: true, want: 41, precond: "0"},
		"another copy under a hold":     {current: 57, held: true, want: 57, precond: "0"},
		"already cleaned up":            {want: 99, precond: "0"},
		"another upload replaced it":    {current: 57, want: 57, precond: "0"},
		"another upload wins the race":  {current: 41, raced: 58, want: 58, precond: "41"},
		"another upload creates it now": {raced: 58, want: 58, precond: "0"},
		"lookup fails":                  {current: 41, lookup: http.StatusForbidden, wantError: true},
	} {
		t.Run(name, func(t *testing.T) {
			current, precond := tc.current, ""
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch {
				case r.Method == http.MethodPost:
					precond = r.URL.Query().Get("ifGenerationMatch")
					if precond != strconv.FormatInt(current, 10) {
						http.Error(w, "generation", http.StatusPreconditionFailed)
						return
					}
					current = 99
				case tc.lookup != 0:
					http.Error(w, "lookup", tc.lookup)
					return
				case current == 0:
					current = tc.raced
					http.Error(w, "missing", http.StatusNotFound)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				if _, err := fmt.Fprintf(w, `{"generation":"%d","temporaryHold":%t}`, current, tc.held); err != nil {
					t.Error(err)
				}
				if r.Method == http.MethodGet && tc.raced != 0 {
					current = tc.raced
				}
			}))
			defer server.Close()
			client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev", Codec: crypt.New(strings.Repeat("a", 32))}
			key := session.OriginalKey("content", 1)
			ref, held, err := store.Restage(t.Context(), queuetest.Admitting(t, "owner"), key, session.ObjectRef{Generation: 41}, []byte("audio"))
			if (err != nil) != tc.wantError || ref.Generation != tc.want || held != (tc.held && ref.Generation == tc.current) || precond != tc.precond {
				t.Fatalf("generation %d with precondition %q: %v", ref.Generation, precond, err)
			}
		})
	}
}
