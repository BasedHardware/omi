package apidreplay

import (
	"net/http"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

func TestAppTasksPython(t *testing.T) {
	auth := make(apix.Authenticators)
	replaySerial(t, unpackCases(t, "app-tasks"), func(_ *testing.T, e env) apix.Unit {
		store := appsstore.New(e.Docs, e.Redis, e.Clock)
		auth[apix.AuthDevAPIKey] = appsstore.AppAuth{Store: store}

		return appscatalog.TaskUnit(store)
	}, func(d *apitest.Deps) { d.Auth = auth; d.Gate = appsstore.AppGate{Gate: d.Gate} })
}

func integrationRequest(req *http.Request) *http.Request {
	return req.WithContext(appsstore.AppContext(req.Context()))
}
