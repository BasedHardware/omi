package taskintegrationsstore

import (
	"context"
	"errors"
	"slices"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestConnectionQueryRequestsOnlyStatusAndDestinationAcrossPages(t *testing.T) {
	t.Parallel()
	first := make([]docstore.ScanRow, 100)
	for i := range first {
		first[i] = docstore.ScanRow{Path: "users/uid-test-1/task_integrations/a"}
	}
	scans := 0
	call := apitest.CallForTest(t, "uid-test-1")
	connections, err := scanConnections(t.Context(), call, func(_ context.Context, live docstore.Live, page docstore.GroupScan) ([]docstore.ScanRow, error) {
		scans++
		if live.Tenant() != "uid-test-1" || page.Collection != "task_integrations" || !slices.Equal(page.Fields, []string{"connected", "workspace_gid", "project_gid", "team_id", "space_id", "list_id", "default_list_id"}) {
			t.Fatalf("unapproved document query: %+v", page)
		}
		if scans == 1 && page.AfterPath == "" {
			return first, nil
		}
		if scans == 2 && page.AfterPath == first[len(first)-1].Path {
			return []docstore.ScanRow{{Path: "users/uid-test-1/task_integrations/b", Fields: map[string]any{"connected": true, "list_id": "l1", "team_id": ""}}}, nil
		}
		t.Fatalf("unexpected continuation: %+v", page)
		return nil, nil
	})
	if err != nil || scans != 2 || len(connections) != 2 || connections["a"].Connected || !connections["b"].Connected {
		t.Fatalf("connections=%v scans=%d err=%v", connections, scans, err)
	}
	if b := connections["b"]; b.ListID == nil || *b.ListID != "l1" || b.TeamID != nil || connections["a"].ListID != nil {
		t.Fatalf("destination ids: a=%+v b=%+v", connections["a"], b)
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
	input := taskintegrations.Mutation{Now: now, Key: "would-recreate", Body: taskintegrations.Document{
		"surface": "suggested", "subject_kind": "task", "subject_id": "task-1",
		"expires_at": now.Add(time.Hour), "dedupe_key": "dedupe-1",
	}}
	if _, err := store.Intervene(t.Context(), call, input); !errors.Is(err, docstore.ErrOwnerDeleting) {
		t.Fatalf("deleted owner was not refused: %v", err)
	}
	id := taskintegrations.StableID("intervention", uid, "0", "suggested", string(input.Key))
	if emulator.Exists(t, "users/"+uid+"/task_interventions/"+id) {
		t.Fatal("receipt recreated deleted account state")
	}
}

func TestLegacyProviderFlagsUsePythonTruthiness(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	const owner = "uid-task-legacy"
	for key, flag := range map[string]any{"zero": 0, "negative": -1, "empty": []any{}, "text": "false", "float": 0.5} {
		if _, err := b.Raw.Doc("users/"+owner+"/task_integrations/"+key).Set(t.Context(), map[string]any{"connected": flag}); err != nil {
			t.Fatal(err)
		}
	}
	got, err := New(b.Store, nil, nil, nil).Status(t.Context(), apitest.CallForTest(t, owner))
	if err != nil {
		t.Fatal(err)
	}
	for key, want := range map[taskintegrations.AppKey]bool{"zero": false, "negative": true, "empty": false, "text": true, "float": true} {
		if c, ok := got.Connections[key]; !ok || c.Connected != want {
			t.Errorf("%s: %+v, want connected=%v", key, c, want)
		}
	}
}
