package main

import (
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestUnavailableMetadata(t *testing.T) {
	_, _, _, q := openSessionHTTPTestStores(t)
	ctx := t.Context()
	key := session.IdempotencyKey(strings.Repeat("a", 64))
	c := session.Chunk{Key: key, Object: session.ObjectRef{URI: handoverURI("fixture", key), Generation: 17}}
	for _, tc := range []struct {
		label, extra string
		ok           bool
	}{
		{"present", "", true}, {"other generation", ",\"generation\":\"19\"", false}, {"empty", ",\"size\":\"0\"", false},
		{"held", ",\"temporaryHold\":true", false}, {"event", ",\"eventBasedHold\":true", false},
		{"deleted", ",\"timeDeleted\":\"2026-01-01T00:00:00Z\"", false}, {"soft", ",\"softDeleteTime\":\"2026-01-01T00:00:00Z\"", false},
		{"gone", "", false},
	} {
		t.Run(tc.label, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodGet || r.URL.Query().Get("generation") != "17" || r.URL.Query().Get("alt") == "media" || !strings.Contains(r.URL.Query().Get("fields"), "size") {
					t.Error("unexpected metadata request")
				}
				if tc.label == "gone" {
					w.WriteHeader(http.StatusNotFound)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				body := "{\"generation\":\"17\",\"size\":\"4096\""
				if tc.label == "empty" {
					body = "{\"generation\":\"17\""
				}
				if tc.label == "other generation" {
					body = "{\"size\":\"4096\""
				}
				if _, err := fmt.Fprint(w, body+tc.extra+"}"); err != nil {
					t.Error(err)
				}
			}))
			defer srv.Close()
			svc, err := gcs.NewService(ctx, option.WithEndpoint(srv.URL), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			objects := batchobjects.SessionObjects{Objects: svc.Objects, Bucket: "fixture", Namespace: "test"}
			copies := batchobjects.FinishCopies{SessionObjects: objects}
			err = q.Tenant(ctx, "fixture", func(sc *queue.Scope) error {
				present, e := copies.Stored(ctx, sc.Admitting(), []session.Chunk{c})
				if tc.label == "gone" {
					if e != nil || len(present) != 1 || present[0] {
						t.Error("explicit absence must be distinct from an error")
					}
					return nil
				}
				if (tc.ok && (e != nil || len(present) != 1 || !present[0])) || (!tc.ok && e == nil) {
					t.Errorf("got %v, error %v", present, e)
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}
