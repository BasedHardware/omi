package syncstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Refused by its own row, the phone would be told that the upload is busy for five minutes.
func TestAnUploadWhoseCommitReplyWasLostIsStillClaimed(t *testing.T) {
	b, lost := docstoretest.OpenLossy(t, "staging")
	ops := New[*docstore.Tx](docstore.Doc)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: "u"}})
	claim := func(token string) (won bool) {
		t.Helper()
		err := b.Store.Fenced(t.Context(), call, "u", func(tx *docstore.Tx) (err error) {
			won, err = ops.Claim(tx, "u", "job", "", map[string]any{"token": token, "state": "staging"})
			return err
		})
		if err != nil {
			t.Fatal(err)
		}
		return won
	}
	if !claim("mine") || lost() != 1 {
		t.Fatalf("the upload lost its own claim after %d lost replies", lost())
	}
	if claim("other") {
		t.Fatal("a second upload took a held claim")
	}
}
