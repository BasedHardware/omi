package recording

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// Invalid input must never reach the adapter.
func TestInvalidDelivery(t *testing.T) {
	if err := Deliver(t.Context(), nil, queuetest.Admitting(t, "owner"), "span", Fact{}); err == nil {
		t.Fatal("accepted an unidentifiable fact")
	}
}
