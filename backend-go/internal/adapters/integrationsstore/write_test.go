package integrationsstore_test

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestIntegrationWritesRecheckDeletionAfterAdmission(t *testing.T) {
	b := docstoretest.Open(t)
	store, err := integrationsstore.New(b.Store)
	if err != nil {
		t.Fatal(err)
	}
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: owner}})
	const path = "users/" + owner + "/integrations/apple_health"
	seedDoc(t, b, path, map[string]any{"connected": false})
	seedDoc(t, b, "account_deletions/"+owner, map[string]any{"uid": owner, "wipe_status": "pending_deletion"})
	if err = store.Save(t.Context(), call, "apple_health", map[string]any{"connected": true}, time.Unix(1, 0)); err == nil {
		t.Fatal("save succeeded during deletion")
	}
	if _, err = store.Disconnect(t.Context(), call, "apple_health"); err == nil {
		t.Fatal("disconnect succeeded during deletion")
	}
	doc, err := b.Raw.Doc(path).Get(t.Context())
	if err != nil || doc.Data()["connected"] != false {
		t.Fatalf("original connection changed: %v", err)
	}
}
