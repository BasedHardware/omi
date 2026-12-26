package dreamcohortstore

import (
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestControlExpiryAndDeletionFence(t *testing.T) {
	t.Parallel()
	bench := docstoretest.Open(t)
	ctx := t.Context()
	const owner = "uid-test-cohort"
	if _, err := bench.Raw.Doc("users/"+owner).Set(ctx, map[string]any{"name": "Owner"}); err != nil {
		t.Fatal(err)
	}
	call := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: owner}})
	fixed := &clock.Fixed{T: time.Unix(100, 0)}
	store := New(bench.Store, fixed, true)
	if !store.active(ctx, call) {
		t.Fatal("absent control should allow")
	}
	if _, err := bench.Raw.Doc("dream_control/global").Set(ctx, map[string]any{"enabled": false}); err != nil {
		t.Fatal(err)
	}
	fixed.T = fixed.T.Add(9 * time.Second)
	if !store.active(ctx, call) {
		t.Fatal("control expired early")
	}
	bench.Mark(t, owner, map[string]any{"wipe_status": "pending_deletion"})
	if _, err := store.Record(ctx, call, "dev", nil); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deletion fence: %v", err)
	}
	fixed.T = fixed.T.Add(time.Second)
	other := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "uid-test-next"}})
	if store.active(ctx, other) {
		t.Fatal("control still cached")
	}
}
