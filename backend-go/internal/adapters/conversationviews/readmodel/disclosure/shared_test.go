package disclosure

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestSharedCardNeighbour(t *testing.T) {
	d := docstoretest.Open(t)
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: owner}})
	start, mid, end := time.Unix(100, 0), time.Unix(160, 0), time.Unix(200, 0)
	row := map[string]any{"transcript_segments": []any{map[string]any{"start": 0.0, "end": 100.0, "text": "test"}}, "id": "card", "started_at": start, "finished_at": end, "v3_recording_ids": []any{"rec"}}
	claims := []map[string]any{{"conversation_id": "card", "start": start, "end": mid}, {"conversation_id": "other", "start": mid, "end": end}}
	if _, err := d.Raw.Doc("users/"+owner+"/conversations/rec").Set(t.Context(), map[string]any{"recording": true, "claims": claims}); err != nil {
		t.Fatal(err)
	}
	if err := d.Store.ReadTenant(t.Context(), c, func(tx docstore.TenantReadTx) error {
		if _, reduced, e := New(tx, owner).Project(row); reduced || e != nil {
			t.Errorf("owner projection: %v %v", reduced, e)
		}
		if SharedCard(tx, owner, row) {
			t.Error("shared card used neighbour time")
		}
		return nil
	}); err != nil {
		t.Fatal(err)
	}
}
