package usercontentstore

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestNoStatsScanWithoutPeople(t *testing.T) {
	t.Parallel()
	// The zero transaction cannot issue reads.
	if err := new(Store).attachStats(docstore.TenantReadTx{}, "owner", nil, nil); err != nil {
		t.Fatal(err)
	}
}
