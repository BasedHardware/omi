package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"net/http/httptest"
	"strconv"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdcustody"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func TestPendingEraseRestart(t *testing.T) {
	for _, prefix := range []string{pushd.CustodyMediaPrefix, pushd.CustodyManifestPrefix} {
		t.Run(prefix, func(t *testing.T) {
			ctx := t.Context()
			b := docstoretest.Open(t)
			owner := pushdowner.Store{Docs: b.Store, Clock: clock.System{}}
			if _, err := b.Raw.Doc("users/u/deleted_conversations/a").Set(ctx, map[string]any{"conversation_id": "a", "deleted_at": time.Now()}); err != nil {
				t.Fatal(err)
			}
			target := pushd.CustodyErase{Bucket: "private", ConversationID: "a", MediaPath: "raw-live/u/a/m.bin", Path: prefix + "/u/a/m.bin", Generation: 123}
			if err := owner.StageErase(ctx, "u", target, false); !errors.Is(err, pushdowner.ErrAuthority) {
				t.Fatal("bare tombstone staged work", err)
			}
			seedEraseJob(t, b)
			if err := owner.StageErase(ctx, "u", target, false); err != nil {
				t.Fatal(err)
			}
			if err := owner.CheckReusable(ctx, "u", target); err == nil {
				t.Fatal("reused pending object")
			}
			rows, err := b.Raw.Collection("custody_erase_owners/u/pending_custody_erases").Documents(ctx).GetAll()
			if err != nil || len(rows) != 1 {
				t.Fatal("missing durable cleanup", err)
			}
			var recovered pushd.CustodyErase
			if err = rows[0].DataTo(&recovered); err != nil || recovered != target {
				t.Fatal("wrong generation", err)
			}
			var attempts atomic.Int32
			w := eraseTestWriter(t, b, recovered, &attempts)
			checkEraseBlocks(t, b, w, recovered)
			if attempts.Load() != 0 {
				t.Fatal("DELETE while blocked")
			}
			if err = w.RetryErase(ctx, "u", recovered); !errors.Is(err, pushdcustody.ErrStorage) {
				t.Fatal("expected precondition failure", err)
			}
			if !b.Exists(t, "custody_erase_owners/u/pending_custody_erases/"+rows[0].Ref.ID) {
				t.Fatal("lost pending row")
			}
			if err = w.RetryErase(ctx, "u", recovered); err != nil {
				t.Fatal(err)
			}
			if err = w.RetryErase(ctx, "u", recovered); err == nil || attempts.Load() != 2 {
				t.Fatal("recreated settled obligation")
			}
			if err = owner.CheckReusable(ctx, "u", target); err != nil {
				t.Fatal(err)
			}
			t.Logf("RESTART %s conditional=123 blocked=hold,pin,changed attempts=%d pending=0", prefix, attempts.Load())
		})
	}
}

func eraseTestWriter(t *testing.T, b docstoretest.Bench, e pushd.CustodyErase, attempts *atomic.Int32) pushdcustody.Writer {
	t.Helper()
	srv := httptest.NewServer(http.HandlerFunc(func(rw http.ResponseWriter, r *http.Request) {
		q := r.URL.Query()
		gen := strconv.FormatInt(e.Generation, 10)
		if r.Method != http.MethodDelete || q.Get("generation") != gen || q.Get("ifGenerationMatch") != gen || r.URL.Path != "/b/private/o/"+e.Path {
			t.Error("unconditional or wrong object")
		}
		if attempts.Add(1) == 1 {
			rw.WriteHeader(http.StatusPreconditionFailed)
			return
		}
		rw.WriteHeader(http.StatusNoContent)
	}))
	t.Cleanup(srv.Close)
	svc, err := gcs.NewService(t.Context(), option.WithEndpoint(srv.URL+"/"), option.WithHTTPClient(srv.Client()))
	if err != nil {
		t.Fatal(err)
	}
	return pushdcustody.Writer{Bucket: "private", Objects: svc.Objects, Fence: pushdowner.Store{Docs: b.Store, Clock: clock.System{}}}
}

func checkEraseBlocks(t *testing.T, b docstoretest.Bench, w pushdcustody.Writer, e pushd.CustodyErase) {
	t.Helper()
	ctx := t.Context()
	changed := e
	changed.Generation++
	if w.RetryErase(ctx, "u", changed) == nil {
		t.Fatal("accepted changed generation")
	}
	sum := sha256.Sum256([]byte(e.MediaPath))
	for path, fields := range map[string]map[string]any{
		"legal_holds/u": {"active": true},
		"users/u/raw_live_routes/" + hex.EncodeToString(sum[:]): {"receipt": map[string]any{"generation": "123"}, "bucket": e.Bucket, "path": e.MediaPath, "conversation_id": "a"},
	} {
		ref := b.Raw.Doc(path)
		if _, err := ref.Set(ctx, fields); err != nil {
			t.Fatal(err)
		}
		if w.RetryErase(ctx, "u", e) == nil {
			t.Fatal("authority bypassed")
		}
		if _, err := ref.Delete(ctx); err != nil {
			t.Fatal(err)
		}
	}
}

func TestPendingEraseOutranksDeletionSignal(t *testing.T) {
	t.Parallel()
	f := newCustodyFixture()
	f.writer.errs = []error{errors.Join(pushdcustody.ErrDeleted, pushdcustody.ErrStorage, context.DeadlineExceeded)}
	c := f.session(newMetrics())
	c.conversation = "a"
	c.ack = func(context.Context, pushd.Receipt) error { t.Fatal("ACK during pending erase"); return nil }
	if err := c.audio(t.Context(), pushd.CustodyRun{ConversationID: "a", PCM: seconds(1)}); err != nil {
		t.Fatal(err)
	}
	if err := c.cut(t.Context()); !errors.Is(err, errCustodyUnresolved) || !c.unresolved || !c.failed["a"] || c.deleted["a"] || len(c.retained) != 1 {
		t.Fatalf("lost pending erase: %v", err)
	}
	c.tail(t.Context())
	if f.j.count("commit:a") != 1 || value(c.m.custodyWindows.WithLabelValues("deleted")) != 0 {
		t.Fatal("retried or counted as deleted")
	}
}

func seedEraseJob(t *testing.T, b docstoretest.Bench) {
	t.Helper()
	digest := sha256.Sum256([]byte("erasure\x00u\x00a"))
	if _, err := b.Raw.Doc("conversation_erasure_jobs/"+hex.EncodeToString(digest[:20])).Set(t.Context(), map[string]any{"uid": "u", "conversation_id": "a", "accepted_at": time.Now()}); err != nil {
		t.Fatal(err)
	}
}
