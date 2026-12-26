package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/memorystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/memories"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestMemoryListPython(t *testing.T) {
	replay(t, unpackCases(t, "memory-list"), func(_ *testing.T, e env) apix.Unit {
		return memories.ListUnit(memoryProduct(e))
	})
}

func memoryProduct(e env) *memorystore.Product {
	return memorystore.NewProduct(memoryPages(e), crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), e.Variables["OMI_MEMORY_READ_RETRY_BURST"], e.Variables["FIRESTORE_READ_LEVERS"])
}
