package usercontentstore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestNoStatsScanWithoutPeople(t *testing.T) {
	t.Parallel()
	// The zero transaction cannot issue reads.
	if _, err := new(Store).attachStats(t.Context(), docstore.TenantReadTx{}, "owner", nil, nil, time.Time{}); err != nil {
		t.Fatal(err)
	}
}
