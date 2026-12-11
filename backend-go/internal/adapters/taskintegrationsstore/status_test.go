package taskintegrationsstore

import (
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/taskintegrations"
)

func TestConnectionQueryRequestsOnlyConnectedAcrossPages(t *testing.T) {
	t.Parallel()
	parent, err := docstore.Doc("users", "uid-test-1")
	if err != nil {
		t.Fatal(err)
	}
	first := make([]docstore.ScanRow, 100)
	for i := range first {
		first[i] = docstore.ScanRow{Path: "users/uid-test-1/task_integrations/a"}
	}
	scans := 0
	connections, err := scanConnections(parent, func(gotParent docstore.Ref, page docstore.GroupScan) ([]docstore.ScanRow, error) {
		scans++
		if gotParent != parent || page.Collection != "task_integrations" || !slices.Equal(page.Fields, []string{"connected"}) {
			t.Fatalf("unapproved document query: %+v", page)
		}
		if scans == 1 && page.AfterPath == "" {
			return first, nil
		}
		if scans == 2 && page.AfterPath == first[len(first)-1].Path {
			return []docstore.ScanRow{{Path: "users/uid-test-1/task_integrations/b", Fields: map[string]any{"connected": true}}}, nil
		}
		t.Fatalf("unexpected continuation: %+v", page)
		return nil, nil
	})
	if err != nil || scans != 2 || len(connections) != 2 || connections["a"].Connected || !connections["b"].Connected {
		t.Fatalf("connections=%v scans=%d err=%v", connections, scans, err)
	}
}

func TestStoreFenceRefusesReceiptForDeletedOwner(t *testing.T) {
	t.Parallel()
	emulator := docstoretest.Open(t)
	const uid = "uid-test-deleted"
	emulator.Mark(t, uid, map[string]any{"wipe_status": "completed"})
	store := New(emulator.Store, nil, nil, nil)
	now := time.Date(2026, time.December, 1, 12, 0, 0, 0, time.UTC)
	call := apitest.CallForTest(t, uid)
	input := Mutation{Now: now, Key: "would-recreate", Body: taskintegrations.Document{
		"surface": "suggested", "subject_kind": "task", "subject_id": "task-1",
		"expires_at": now.Add(time.Hour), "dedupe_key": "dedupe-1",
	}}
	if _, err := store.Intervene(t.Context(), call, input); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deleted owner was not refused: %v", err)
	}
	id := taskintegrations.StableID("intervention", uid, "0", "suggested", input.Key)
	if emulator.Exists(t, "users/"+uid+"/task_interventions/"+id) {
		t.Fatal("receipt recreated deleted account state")
	}
}
