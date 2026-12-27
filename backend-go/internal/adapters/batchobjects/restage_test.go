package batchobjects

import (
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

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
		event     bool  // the hold is an event-based one
		holdLater bool  // the hold comes between the lookup and the write
		refuse    int   // what the bucket answers to a write it does not take
		want      int64
		precond   string
		wantError bool
	}{
		"ended copy":                    {current: 41, want: 99, precond: "41"},
		"ended copy under a hold":       {current: 41, held: true, want: 41},
		"ended copy, event-based hold":  {current: 41, held: true, event: true, want: 41},
		"another copy under a hold":     {current: 57, held: true, want: 57},
		"already cleaned up":            {want: 99, precond: "0"},
		"another upload replaced it":    {current: 57, want: 57, precond: "0"},
		"another upload wins the race":  {current: 41, raced: 58, want: 58, precond: "41"},
		"another upload creates it now": {raced: 58, want: 58, precond: "0"},
		"held since, answered 403":      {current: 41, holdLater: true, refuse: http.StatusForbidden, want: 41, precond: "41"},
		"held since, answered 412":      {current: 41, holdLater: true, refuse: http.StatusPreconditionFailed, want: 41, precond: "41"},
		"403 without a hold":            {current: 41, refuse: http.StatusForbidden, precond: "41", wantError: true},
		"403 without a copy":            {refuse: http.StatusForbidden, precond: "0", wantError: true},
		"lookup fails":                  {current: 41, lookup: http.StatusForbidden, wantError: true},
	} {
		t.Run(name, func(t *testing.T) {
			current, precond, held := tc.current, "", tc.held
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch {
				case r.Method == http.MethodPost:
					precond = r.URL.Query().Get("ifGenerationMatch")
					if tc.refuse != 0 {
						held = held || tc.holdLater
						http.Error(w, "refused", tc.refuse)
						return
					}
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
				if _, err := fmt.Fprintf(w, `{"generation":"%d","temporaryHold":%t,"eventBasedHold":%t}`, current, held && !tc.event, held && tc.event); err != nil {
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
			ref, reused, err := store.Restage(t.Context(), queuetest.Admitting(t, "owner"), key, session.ObjectRef{Generation: 41}, []byte("audio"))
			if (err != nil) != tc.wantError || ref.Generation != tc.want || reused != held || precond != tc.precond {
				t.Fatalf("generation %d with precondition %q: %v", ref.Generation, precond, err)
			}
		})
	}
}

// Only a copy the bucket no longer has may close the chunk. Any other failure is tried again.
func TestOpenTellsAGoneCopyFromAFailedCall(t *testing.T) {
	for status, gone := range map[int]bool{http.StatusNotFound: true, http.StatusForbidden: false, http.StatusServiceUnavailable: false} {
		server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) { http.Error(w, "no", status) }))
		client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
		if err != nil {
			t.Fatal(err)
		}
		store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev", Codec: crypt.New(strings.Repeat("a", 32))}
		a, key := queuetest.Admitting(t, "owner"), session.OriginalKey("content", 1)
		_, err = store.Open(t.Context(), a, key, session.ObjectRef{URI: "gs://fixture/" + store.prefix("owner", key) + "audio", Generation: 41})
		if errors.Is(err, session.ErrCopyGone) != gone || errors.Is(err, ErrStorageCall) == gone {
			t.Errorf("%d: %v", status, err)
		}
		server.Close()
	}
}

// The bucket deletes a copy by its age. Sound that waits for a person gets a new one, and an erasure still wins.
func TestRenewWritesOnlyAnOldCopyAnew(t *testing.T) {
	day := 24 * time.Hour
	old, young := time.Now().Add(-day-time.Minute).UnixMicro(), time.Now().Add(-day+time.Minute).UnixMicro()
	for name, tc := range map[string]struct {
		current   int64
		held      bool
		erased    bool // the copy goes between the read and the write
		status    int
		writes    int
		unchanged bool
		want      error
	}{
		"old copy":                 {current: old, writes: 1},
		"young copy":               {current: young, unchanged: true},
		"old copy under a hold":    {current: old, held: true, unchanged: true},
		"erased meanwhile":         {current: old, erased: true, writes: 1, want: ErrStorageCall},
		"gone":                     {status: http.StatusNotFound, want: session.ErrCopyGone},
		"the bucket does not tell": {status: http.StatusServiceUnavailable, want: ErrStorageCall},
	} {
		t.Run(name, func(t *testing.T) {
			codec, key := crypt.New(strings.Repeat("a", 32)), session.OriginalKey("content", 1)
			current, writes, sealed := tc.current, 0, ""
			body, err := codec.Seal("owner", []byte("audio:"+string(key)+":clip"))
			if err != nil {
				t.Fatal(err)
			}
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch {
				case tc.status != 0:
					http.Error(w, "no", tc.status)
					return
				case r.Method == http.MethodPost:
					writes++
					if tc.erased {
						current = 0
					}
					if r.URL.Query().Get("ifGenerationMatch") != strconv.FormatInt(current, 10) {
						http.Error(w, "generation", http.StatusPreconditionFailed)
						return
					}
					raw, readErr := io.ReadAll(r.Body)
					if readErr != nil {
						t.Error(readErr)
					}
					sealed, current = string(raw), time.Now().UnixMicro()
				case current == 0:
					http.Error(w, "missing", http.StatusNotFound)
					return
				case r.URL.Query().Get("alt") == "media":
					if _, writeErr := io.WriteString(w, body); writeErr != nil {
						t.Error(writeErr)
					}
					return
				}
				w.Header().Set("Content-Type", "application/json")
				if _, writeErr := fmt.Fprintf(w, `{"generation":"%d","temporaryHold":%t}`, current, tc.held); writeErr != nil {
					t.Error(writeErr)
				}
			}))
			defer server.Close()
			client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/storage/v1/"), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev", Codec: codec}
			ref, err := store.Renew(t.Context(), queuetest.Admitting(t, "owner"), key, time.Now().Add(-day))
			if !errors.Is(err, tc.want) || (err == nil) != (tc.want == nil) || writes != tc.writes {
				t.Fatalf("%v after %d writes", err, writes)
			}
			if err != nil {
				return
			}
			if ref.Generation != current || (ref.Generation == tc.current) != tc.unchanged || !strings.HasSuffix(ref.URI, string(key)+"/audio") {
				t.Fatalf("%+v, the bucket has %d", ref, current)
			}
			if tc.unchanged {
				return
			}
			lines := strings.Split(sealed, "\r\n")
			if !slices.ContainsFunc(lines, func(line string) bool {
				plain, err := codec.Open("owner", line)
				return err == nil && string(plain) == "audio:"+string(key)+":clip"
			}) {
				t.Fatal("the new copy is not the same sound")
			}
		})
	}
}
