package apidreplay

import (
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/stagedtaskstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/stagedtasks"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func desktopCase(id string) bool {
	return strings.HasPrefix(id, "desktop-chat-") || strings.HasPrefix(id, "desktop-realtime-") || strings.HasPrefix(id, "desktop-control-") || strings.HasPrefix(id, "screen-admission-") || strings.HasPrefix(id, "voice-proxy-")
}

func TestScreenAdmissionPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "screen-admission"), func(_ *testing.T, e env) apix.Unit {
		s := stagedtaskstore.ScreenStore{DB: e.Docs, Redis: e.Redis}
		return stagedtasks.ScreenAdmission(s.ScreenEligible, e.Variables["SCREEN_TASK_STOP"], e.Variables["SCREEN_TASK_MIN_MACOS_BUILD"], e.Variables["OMI_DESKTOP_SCREEN_TASK_OPTIN_ONLY"])
	})
}

func TestVoiceProxyPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "voice-proxy"), desktopVoice)
}

func TestDesktopReleasesPython(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "desktop-releases"), desktopVoice)
}

func desktopVoice(t *testing.T, e env) apix.Unit {
	t.Helper()
	prefs, err := voiceproxystore.NewVoicePrefs(e.Docs)
	if err != nil {
		t.Fatal(err)
	}
	key := func(name string) *string {
		if v := e.Variables[name]; v != "" {
			return &v
		}
		return nil
	}
	return voiceproxy.DesktopUnit(prefs, voiceproxy.ClientKeys{Firebase: key("FIREBASE_API_KEY"), Calendar: key("GOOGLE_CALENDAR_API_KEY")}, voiceproxystore.PublicReleases{Docs: e.Docs})
}
