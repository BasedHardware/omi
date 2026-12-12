package pinecone

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

func TestIndex(t *testing.T) {
	ctx := t.Context()
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var in map[string]any
		if err := json.NewDecoder(r.Body).Decode(&in); err != nil {
			t.Error(err)
		}
		if r.Header.Get("Api-Key") != "key" || r.Method != http.MethodPost {
			t.Error("bad request")
		}
		if in["namespace"] == "large" {
			http.Error(w, strings.Repeat("x", 4<<20), http.StatusBadRequest)
			return
		}
		if in["namespace"] == "fail" {
			w.WriteHeader(http.StatusTooManyRequests)
			return
		}
		body := "{}"
		switch r.URL.Path {
		case "/query":
			if in["namespace"] != "ns4" || in["includeMetadata"] != true || in["topK"] != float64(2) {
				t.Error(in)
			}
			filter, ok := in["filter"].(map[string]any)
			if !ok || filter["uid"] != "owner" {
				t.Error(in)
			}
			body = `{"matches":[{"score":0.3,"metadata":{"uid":"owner","action_item_id":"a"}},{"score":0.29,"metadata":{"uid":"owner","action_item_id":"b"}}]}`
		case "/vectors/upsert":
			raw, err := json.Marshal(in["vectors"])
			if err != nil || !strings.Contains(string(raw), `"id":"owner-ai-a"`) || in["namespace"] != "ns4" {
				t.Error(in)
			}
			body = `{"upsertedCount":1}`
		case "/vectors/delete":
			if (in["ids"] == nil) == (in["filter"] == nil) {
				t.Error(in)
			}
		default:
			t.Error(r.URL.Path)
		}
		if _, err := io.WriteString(w, body); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	c, err := New(cloudhttp.Config{HTTP: server.Client(), BaseURL: server.URL, Timeout: 3 * time.Second}, "key")
	if err != nil {
		t.Fatal(err)
	}
	a, err := NewActions(c, clock.Fixed{}, func(_ context.Context, op, text string) ([]float64, error) {
		if op == "" || text != "words" {
			t.Error(op, text)
		}
		return []float64{1}, nil
	})
	if err != nil {
		t.Fatal(err)
	}
	ids, err := a.Search(ctx, call, " words ", 2)
	if err != nil || !slices.Equal(ids, []string{"a"}) {
		t.Fatal(ids, err)
	}
	for _, remove := range []bool{false, true} {
		if err = a.apply(ctx, "owner", "op", actionitems.VectorChange{ID: "a", Description: "words", Delete: remove}); err != nil {
			t.Fatal(err)
		}
	}
	if err = a.Reconcile(ctx, queue.Guarded{}, nil); !errors.Is(err, queue.ErrLease) {
		t.Fatal(err)
	}
	if err = c.DeleteFilter(ctx, "ns2", map[string]any{"uid": map[string]string{"$eq": "owner"}}); err != nil {
		t.Fatal(err)
	}
	if err = c.DeleteIDs(ctx, "fail", ids); !cloudhttp.Status(err, http.StatusTooManyRequests) {
		t.Fatal(err)
	}
	if err = c.DeleteIDs(ctx, "large", ids); !errors.Is(err, cloudhttp.ErrLimit) {
		t.Fatal(err)
	}
	stopped, cancel := context.WithCancel(ctx)
	cancel()
	if err = c.DeleteIDs(stopped, "ns2", ids); !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
}
