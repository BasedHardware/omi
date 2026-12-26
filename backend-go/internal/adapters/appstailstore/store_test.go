package appstailstore_test

import (
	"errors"
	"os"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestSingleUse(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	s := appstailstore.Store{Redis: client, Prefix: redistest.Unique(t, "tail")}
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	if err := s.State(ctx, c, "state", "app"); err != nil {
		t.Fatal(err)
	}
	var wins atomic.Int32
	var wg sync.WaitGroup
	for range 8 {
		wg.Go(func() {
			id, uid, err := s.Consume(ctx, c, "state")
			if err != nil {
				t.Error(err)
			}
			if id == "app" && uid == "owner" {
				wins.Add(1)
			}
		})
	}
	wg.Wait()
	if wins.Load() != 1 {
		t.Fatal(wins.Load())
	}
}

func TestVerifierAndDeletionFence(t *testing.T) {
	client := redistest.Open(t, os.Getenv)
	b := docstoretest.Open(t)
	s := appstailstore.Store{Redis: client, Docs: b.Store, Prefix: redistest.Unique(t, "tail")}
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	ref := b.Raw.Doc("plugins_data/app")
	if _, err := ref.Set(ctx, map[string]any{"uid": "owner", "external_integration": map[string]any{"mcp_oauth_tokens": map[string]any{"code_verifier": "old"}}}); err != nil {
		t.Fatal(err)
	}
	before, err := s.App(ctx, c, "app")
	if err != nil {
		t.Fatal(err)
	}
	ch := appstail.Change{Owner: "owner", ID: "app", Before: before, Fields: map[string]any{"status": "approved"}}
	if _, err = ref.Set(ctx, map[string]any{"uid": "owner", "external_integration": map[string]any{"mcp_oauth_tokens": map[string]any{"code_verifier": "new"}}}); err != nil {
		t.Fatal(err)
	}
	if err = s.Apply(ctx, c, ch); !errors.Is(err, appstail.ErrChanged) {
		t.Fatalf("stale callback: %v", err)
	}
	if _, err = b.Raw.Doc("account_deletions/owner").Set(ctx, map[string]any{"wipe_status": "pending"}); err != nil {
		t.Fatal(err)
	}
	if err = s.Apply(ctx, c, ch); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deletion: %v", err)
	}
}

func TestANonceWhoseReplyWasLostIsSpentByItsCaller(t *testing.T) {
	prefix := redistest.Unique(t, "tail")
	client, lost := redistest.Lossy(t, os.Getenv, prefix)
	s := appstailstore.Store{Redis: client, Prefix: prefix}
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	for _, want := range []bool{true, false} {
		if fresh, err := s.Claim(t.Context(), c, "digest", time.Minute); err != nil || fresh != want {
			t.Fatalf("claim = %t, %v; want %t", fresh, err, want)
		}
	}
	if lost() != 1 {
		t.Fatalf("%d lost replies", lost())
	}
}
