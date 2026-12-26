package apidreplay

import (
	"encoding/json"
	"os"
	"strconv"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/updatesstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestDesktopControl(t *testing.T) {
	replay(t, "../../internal/api/updates/testdata/control", desktopControl)
}

func desktopControl(_ *testing.T, e env) apix.Unit {
	return updates.Control(updatesstore.NewDocuments(e.Docs), nil, nil, e.Clock, "apitest-beta-promotion-token-0123456789abcdef", "apitest-preview-publish-key-0123456789abcdef")
}

func TestDesktopValidation(t *testing.T) {
	host := os.Getenv("FIRESTORE_EMULATOR_HOST")
	if host == "" && os.Getenv("TEST_FIRESTORE_REQUIRED") != "1" {
		t.Skip("run through scripts/with-firestore.sh")
	}
	if host == "" {
		t.Fatal("missing Firestore emulator")
	}
	redis := redistest.Open(t, os.Getenv)
	var cases []json.RawMessage
	readDesktopRecording(t, "updates/rules/testdata/validation", &cases)
	if len(cases) != 75 {
		t.Fatalf("got %d validation cases", len(cases))
	}
	auth := desktopControlAuth(t)
	for i, c := range cases {
		t.Run(strconv.Itoa(i), func(t *testing.T) { replayOne(t, "", host, redis, c, desktopControl, []mountOption{auth}) })
	}
}

func desktopControlAuth(t *testing.T) mountOption {
	t.Helper()
	admin, err := apix.NewAdminKey(apitest.TestAdminKey, true)
	if err != nil {
		t.Fatal(err)
	}
	return func(deps *apitest.Deps) {
		deps.Auth = make(apix.Authenticators)
		deps.Auth[apix.AuthAdminKey] = updates.ControlAdmin(admin, false)
	}
}
