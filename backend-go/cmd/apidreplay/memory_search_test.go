package apidreplay

import (
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestMemorySearchPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "memory-search"), func(_ *testing.T, e env) apix.Unit {
		product := memoryProduct(e)
		if n, err := strconv.Atoi(e.Variables["OMI_MEMORY_SEARCH_MAX_SCAN_ROWS"]); err == nil && n > 0 {
			product.SearchScanRows = n
		}
		return memories.SearchUnit(product)
	})
}
