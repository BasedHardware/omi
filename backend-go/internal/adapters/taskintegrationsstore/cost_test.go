package taskintegrationsstore_test

import (
	"context"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/taskintegrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/pilot"
	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// Count actual emulator RPCs, including no-op writes invisible in the final document.
func TestReceiptAndProjectionCosts(t *testing.T) {
	f := newFixture(t, nil, nil)
	host := os.Getenv(docstoretest.HostEnv)
	// The SDK's automatic emulator connection bypasses accounting interceptors.
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(f.bench.Raw.Doc("users/"+uid).Path, "/")[1]
	reads, writes := 0, 0
	docs, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read:    func(_, _, _ string, count int) { reads += count },
		Write:   func(_, _, _ string) { writes++ },
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := docs.Close(); err != nil {
			t.Error(err)
		}
	})
	peer := &completion{calls: 1}
	store := taskintegrationsstore.New(docs, nil, peer, nil)
	unit := taskintegrations.Unit(store, clock.Fixed{T: f.now}, func(platform, hash string) string {
		return (pilot.Device{Platform: platform, Hash: hash}).ClientDeviceID()
	})
	f.http = apitest.Handler(unit, apitest.Deps{Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}})
	check := func(wantReads, wantWrites int) {
		t.Helper()
		if reads != wantReads || writes != wantWrites {
			t.Fatalf("reads/writes %d/%d, want %d/%d", reads, writes, wantReads, wantWrites)
		}
		reads, writes = 0, 0
	}
	empty := f.call("GET", "/v1/task-integrations", nil, nil, 200)
	if v, present := empty["default_app"]; !present || v != nil {
		t.Fatalf("expected explicit null: %v", empty)
	}
	check(3, 0) // fence, connections query, root
	f.call("GET", "/v1/task-integrations/default", nil, nil, 200)
	check(2, 0)
	f.call("GET", base+"debug/evaluations/missing", nil, map[string]string{"X-Omi-Debug": "true"}, 404)
	check(5, 0) // fence and generation twice, decision once
	intervention := f.call("POST", base+"interventions", f.intervention("task", "task-1"), headers("source"), 200)
	check(3, 1)
	data := row{"subject_kind": "task", "subject_id": "task-1", "action": "dismiss", "reason": "already_handled", "intervention_id": intervention["intervention_id"]}
	f.call("POST", base+"feedback", data, headers("feedback"), 200)
	check(7, 3) // feedback and override, then link exactly once
	f.call("POST", base+"feedback", data, headers("feedback"), 200)
	check(8, 0) // replay also checks the existing override
}
