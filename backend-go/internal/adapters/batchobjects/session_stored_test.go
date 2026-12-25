package batchobjects

import (
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestStoredFindsOnlyTheExactGeneration(t *testing.T) {
	key := session.OriginalKey("content", 1)
	for name, tc := range map[string]struct {
		current string // the generation under the name, empty for none
		status  int    // a failure of the bucket itself
		held    bool
		event   bool   // an event-based hold
		marks   string // the copy's metadata
		want    session.StoredCopy
		err     error
	}{
		"stored":             {current: "42", want: session.StoredCopy{Found: true}},
		"our hold":           {current: "42", held: true, marks: `"mux-held-audio":"chief-20261223"`, want: session.StoredCopy{Found: true, Held: true}},
		"our mark, no hold":  {current: "42", marks: `"mux-held-audio":"chief-20261223"`, want: session.StoredCopy{Found: true}},
		"our mark, not ours": {current: "42", held: true, marks: `"mux-held-audio":"other"`, want: session.StoredCopy{Found: true, Barred: true}},
		"a legal hold":       {current: "42", held: true, marks: `"legal_hold_owner":"support_legal_hold"`, want: session.StoredCopy{Found: true, Barred: true}},
		"our and a legal hold": {current: "42", held: true, marks: `"mux-held-audio":"chief-20261223","legal_hold_owner":"support_legal_hold"`,
			want: session.StoredCopy{Found: true, Barred: true}},
		"an event-based hold": {current: "42", event: true, want: session.StoredCopy{Found: true, Barred: true}},
		"ours and an event-based hold": {current: "42", held: true, event: true, marks: `"mux-held-audio":"chief-20261223"`,
			want: session.StoredCopy{Found: true, Barred: true}},
		"a hold without a mark": {current: "42", held: true, want: session.StoredCopy{Found: true, Barred: true}},
		"must not be opened":    {current: "42", held: true, marks: `"mux-keep":"pre-pairing"`, want: session.StoredCopy{Found: true, Barred: true}},
		"ours, must not be opened": {current: "42", held: true, marks: `"mux-held-audio":"chief-20261223","mux-keep":"pre-pairing"`,
			want: session.StoredCopy{Found: true, Barred: true}},
		"deleted":             {},
		"replaced":            {current: "43"},
		"no access":           {current: "42", status: http.StatusForbidden, err: ErrStorageCall},
		"too many requests":   {current: "42", status: http.StatusTooManyRequests, err: ErrStorageCall},
		"storage unavailable": {current: "42", status: http.StatusServiceUnavailable, err: ErrStorageCall},
	} {
		t.Run(name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				q := r.URL.Query()
				if r.Method != http.MethodGet || q.Get("alt") == "media" {
					t.Errorf("not a metadata read: %s %s", r.Method, r.URL)
				}
				if tc.status != 0 {
					http.Error(w, "bucket", tc.status)
					return
				}
				if q.Get("generation") != tc.current {
					http.Error(w, "missing", http.StatusNotFound)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				marks, event := tc.marks, tc.event && strings.Contains(q.Get("fields"), "eventBasedHold")
				if !strings.Contains(q.Get("fields"), "metadata") {
					marks = "" // the bucket sends only what was asked for
				}
				if _, err := fmt.Fprintf(w, `{"generation":%q,"temporaryHold":%t,"eventBasedHold":%t,"metadata":{%s}}`, tc.current, tc.held, event, marks); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			store := SessionObjects{Objects: client.Objects, Bucket: "fixture", Namespace: "batch_pipeline_dev"}
			a := queuetest.Admitting(t, "owner")
			ref := session.ObjectRef{URI: "gs://fixture/" + store.prefix("owner", key) + "audio", Generation: 42}
			got, err := store.Stored(t.Context(), a, []session.Chunk{{Key: key, Object: ref}})
			if !errors.Is(err, tc.err) || err == nil && !slices.Equal(got, []session.StoredCopy{tc.want}) {
				t.Fatalf("stored = %v %v", got, err)
			}
		})
	}
}
