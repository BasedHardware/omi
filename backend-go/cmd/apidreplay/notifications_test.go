package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usernotificationstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/usernotifications"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestNotificationRegistration(t *testing.T) {
	replay(t, "testdata/user-notifications", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		store := usernotificationstore.New(e.Docs)
		return usernotifications.Unit(store, store, usernotificationstore.NewActivity(store, e.Redis, e.Clock, e.Log))
	})
}
