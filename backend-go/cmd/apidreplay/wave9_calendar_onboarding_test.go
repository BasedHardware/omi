package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestWave9CalendarOnboarding(t *testing.T) {
	t.Parallel()
	replay(t, "testdata/calendar-onboarding", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		return integrationstail.CalendarOnboarding(integrationstailstore.Store{Docs: e.Docs}, e.Clock)
	})
}
