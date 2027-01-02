package apidreplay

import (
	"encoding/json"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportchat"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// The signature binds the recorded uid, which the shared replay renames for every run. This unit
// has no store to isolate, so its cases run under their own uid and the token must match exactly.
func TestSupportChat(t *testing.T) {
	files, err := filepath.Glob("testdata/support-chat/*-*.json")
	if err != nil || len(files) != 2 {
		t.Fatalf("%d cases: %v", len(files), err)
	}
	for _, file := range files {
		raw, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		var c parityCase
		if err = json.Unmarshal(raw, &c); err != nil || c.Then == nil || c.ExpectGo != nil {
			t.Fatalf("%s: expected a Python recording: %v", file, err)
		}
		t.Run(c.ID, func(t *testing.T) {
			now := clock.Fixed{T: c.Given.Clock}
			kit := apitest.Open(t, supportchat.Unit(c.Given.Variables["INTERCOM_MESSENGER_SECRET"], now), apitest.Deps{
				Gate: apitest.OpenGate{}, Limiter: apitest.Unlimited{}, ActivityHook: apitest.IgnoreActivity, Clock: now,
			})
			got := httptest.NewRecorder()
			kit.Handler().ServeHTTP(got, request(t, c))
			checkReplayResponse(t, got, c.Then, window{}, c.ID)
		})
	}
}
