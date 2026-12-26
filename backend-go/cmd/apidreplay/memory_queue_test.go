package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestMemoryQueuePython(t *testing.T) {
	replay(t, unpackCases(t, "memory-queue"), func(_ *testing.T, e env) apix.Unit {
		return memories.QueueUnit(memorystore.Queue{Docs: e.Docs, Clock: e.Clock})
	})
}
