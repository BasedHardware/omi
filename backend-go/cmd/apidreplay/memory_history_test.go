package apidreplay

import (
	"strconv"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestMemoryHistoryPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "memory-history"), func(_ *testing.T, e env) apix.Unit {
		return memories.HistoryUnit(memoryPages(e))
	})
}

func memoryPages(e env) memorystore.History {
	h := memorystore.History{Docs: e.Docs, Clock: e.Clock, ReviewArchive: true, Cursors: memorystore.MCPCursors{Key: e.Variables["MEMORY_V3_CURSOR_SECRET"], TTL: 24 * time.Hour}, MaxDocuments: 25000, ReadBudget: 24 * time.Second}
	if n, err := strconv.Atoi(e.Variables["OMI_LIST_READ_MAX_DOCUMENTS"]); err == nil && n > 0 {
		h.MaxDocuments = n
	}
	if v, err := strconv.ParseFloat(e.Variables["OMI_LIST_READ_BUDGET_SECONDS"], 64); err == nil {
		h.ReadBudget = time.Duration(v * float64(time.Second))
	}
	return h
}
