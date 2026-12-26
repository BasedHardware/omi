package adminopstailstore_test

import (
	"errors"
	"testing"
	"time"

	store "github.com/BasedHardware/omi/backend-go/internal/adapters/adminopstailstore"
	api "github.com/BasedHardware/omi/backend-go/internal/api/adminopstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestCreditChangeInvalidatesPreview(t *testing.T) {
	ctx := t.Context()
	b := docstoretest.Open(t)
	s := store.Store{DB: b.Store}
	caller := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthSupportCaller, RateKey: "fixture@example.org"}})
	const key = "support_transcription_credit"
	before := api.Object{"g": api.Object{"seconds": int64(20)}}
	current := api.Object{"g": api.Object{"seconds": int64(70)}}
	put(t, b, "users/target", api.Object{key: current})
	grant := func() error {
		return s.Grant(ctx, caller, "target", api.Digest(before), current, time.Unix(1767312000, 0))
	}
	if err := grant(); !errors.Is(err, api.ErrCreditChanged) {
		t.Fatalf("stale grant: %v", err)
	}
	if err := s.Revoke(ctx, caller, "target", "g", api.Digest(before)); !errors.Is(err, api.ErrCreditChanged) {
		t.Fatalf("stale revoke: %v", err)
	}
	raw, found, err := s.Credit(ctx, caller, "target")
	if err != nil || !found || api.Digest(raw) != api.Digest(current) {
		t.Fatalf("changed balance: %v", err)
	}
	put(t, b, "users/target", api.Object{key: before})
	b.Mark(t, "target", api.Object{"wipe_status": "pending_deletion"})
	if err = grant(); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("grant while deleting: %v", err)
	}
	if err = s.Revoke(ctx, caller, "target", "g", api.Digest(before)); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("revoke while deleting: %v", err)
	}
	rows, err := b.Raw.Collection("go_paid_releases").Documents(ctx).GetAll()
	if err != nil || len(rows) > 0 {
		t.Fatalf("release count %d: %v", len(rows), err)
	}
}
