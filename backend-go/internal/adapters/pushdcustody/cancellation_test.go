package pushdcustody

import (
	"bytes"
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

type cancellationFence struct{ *fence }

func (f cancellationFence) CheckCommitted(ctx context.Context, uid, cid string) (bool, error) {
	if err := ctx.Err(); err != nil {
		return false, err
	}
	return f.fence.CheckCommitted(ctx, uid, cid)
}

func TestAcknowledgedMediaCleanupOnCancellation(t *testing.T) {
	for _, encrypted := range []bool{false, true} {
		for _, timing := range []string{"upload", "prepare", "cancelOnly"} {
			t.Run("encrypted="+strconv.FormatBool(encrypted)+"/"+timing, func(t *testing.T) {
				f := &fence{}
				store, w := writer(t, f)
				w.Fence = cancellationFence{f}
				mark := func() {
					f.mu.Lock()
					defer f.mu.Unlock()
					f.tombstoned = true
				}
				server := httptest.NewServer(http.HandlerFunc(func(rw http.ResponseWriter, r *http.Request) {
					if r.Method == http.MethodPost && timing == "upload" {
						body, err := io.ReadAll(r.Body)
						if err != nil {
							t.Error(err)
							return
						}
						r.Body = io.NopCloser(bytes.NewReader(body))
						mark()
						if _, _, visible := store.counts(); visible != 0 {
							t.Error("purge must see an empty prefix")
						}
					}
					store.serve(rw, r)
				}))
				defer server.Close()
				svc, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
				if err != nil {
					t.Fatal(err)
				}
				w.Objects = svc.Objects
				ctx, cancel := context.WithCancel(t.Context())
				defer cancel()
				prepared := false
				receipt, err := w.commit(ctx, "uid-1", encrypted, window(t, "conv-1"), func(media pushd.MediaRef, capture []pushd.JSONMember, frames []pushd.CustodyFrame) ([]byte, error) {
					prepared = true
					if timing == "prepare" {
						mark()
					}
					cancel()
					return pushd.Manifest(media, capture, frames)
				})
				inserts, deletes, visible := store.counts()
				if receipt.Path != "" || inserts != 1 || prepared != (timing != "upload") {
					t.Fatalf("receipt=%q inserts=%d prepared=%t", receipt.Path, inserts, prepared)
				}
				if timing == "cancelOnly" {
					if !errors.Is(err, context.Canceled) || deletes != 0 || visible != 1 {
						t.Fatalf("unmarked media: %v deletes=%d visible=%d", err, deletes, visible)
					}
				} else if !errors.Is(err, ErrDeleted) || deletes != 1 || visible != 0 {
					t.Fatalf("marked media: %v deletes=%d visible=%d", err, deletes, visible)
				}
			})
		}
	}
}
