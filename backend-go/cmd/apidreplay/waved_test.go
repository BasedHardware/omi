package apidreplay

import (
	"crypto/sha256"
	"fmt"
	"testing"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/edgestore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/edge"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestWavedPython(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"wave-control", candidateReadsUnit},
		{"wave-profile", ownerWrites},
		{"wave-preferences", usersReplayUnit},
		{"wave-dismiss", telemetryReplayUnit},
		{"wave-notifications", func(_ *testing.T, e env) apix.Unit {
			s := usernotificationstore.New(e.Docs)
			return usernotifications.Unit(s, s, usernotificationstore.NewActivity(s, e.Redis, e.Clock, e.Log))
		}},
		{"wave-chat", chatSessionsUnit},
		{"wave-goals", goalReadsUnit},
		{"wave-legacy", candidateReadsUnit},
		{"wave-edge", func(_ *testing.T, e env) apix.Unit {
			return edge.Unit(edge.Ports{
				Flags:  edgestore.NewFlags(edgestore.FlagsConfig{}, e.Clock, e.Log),
				Trends: edgestore.NewTrends(e.Docs, e.Docs),
				Clock:  e.Clock,
				Config: edge.Config{FlagsMaxAge: edge.DefaultFlagsMaxAge},
			})
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replay(t, "testdata/"+tc.name, tc.mount, func(deps *apitest.Deps) { deps.RecordsActivity = records })
		})
	}
}

// The recorder consumes four deterministic UUIDs during application startup.
func mutationID(e env) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("parity-id:%d:4", e.IDSeed)))
	id := uuid.UUID(sum[:16])
	id[6] = id[6]&15 | 64
	id[8] = id[8]&63 | 128
	return id.String()
}

func TestMutationPython(t *testing.T) {
	t.Parallel()
	records := pythonRecords(t)
	for _, tc := range []struct {
		name  string
		mount build
	}{
		{"mutation-folder", folderUnit},
		{"mutation-item", itemUnit},
		{"mutation-goal-cache", goalReadsUnit},
		{"mutation-goal", goalReadsUnit},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			replay(t, "testdata/"+tc.name, tc.mount, func(d *apitest.Deps) { d.RecordsActivity = records })
		})
	}
}
