package apidreplay

import (
	"bytes"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/appsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestAppOAuthPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "app-oauth"), func(_ *testing.T, e env) apix.Unit {
		var seed [32]byte
		for i := range seed {
			seed[i] = byte(i)
		}
		web := appscatalog.FirebaseWeb{APIKey: e.Variables["FIREBASE_API_KEY"], Domain: e.Variables["FIREBASE_AUTH_DOMAIN"], Project: "demo-consent"}
		return appscatalog.AuthorizeUnit(appsstore.New(e.Docs, nil, e.Clock), web, bytes.NewReader(seed[:]).Read)
	})
}
