package integrationsstore

import (
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestReapRechecksWorkerState(t *testing.T) {
	bench := docstoretest.Open(t)
	ctx := t.Context()
	s, err := New(bench.Store)
	if err != nil {
		t.Fatal(err)
	}
	now := time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)
	s.Clock = clock.Fixed{T: now}
	const uid = "import-owner"
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: uid}})
	for id, patch := range map[string]map[string]any{
		"renewed": {"heartbeat_at": now}, "settled": {"status": "completed"}, "leased": {"lease_expires_at": now.Add(time.Minute)},
		"staged": {"upload_bucket": "test", "upload_blob": "imports/import-owner/staged.zip"},
	} {
		ref := bench.Raw.Doc("import_jobs/" + id)
		row := map[string]any{"id": id, "uid": uid, "status": "processing", "created_at": now.Add(-time.Hour)}
		current := maps.Clone(row)
		maps.Copy(current, patch)
		if _, err = ref.Set(ctx, current); err != nil {
			t.Fatal(err)
		}
		before, e := ref.Get(ctx)
		if e != nil {
			t.Fatal(e)
		}
		result, e := s.reap(ctx, c, id, row)
		if e != nil || result["status"] != "processing" {
			t.Fatalf("%s: %v, %v", id, result, e)
		}
		after, e := ref.Get(ctx)
		if e != nil || !after.UpdateTime.Equal(before.UpdateTime) {
			t.Fatalf("%s changed: %v", id, e)
		}
	}
}
