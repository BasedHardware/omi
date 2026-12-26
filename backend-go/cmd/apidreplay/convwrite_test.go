package apidreplay

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/livepoll"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestLivePolls(t *testing.T) {
	replay(t, "testdata/convwrite", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		cfg := conversationviews.ListConfig{Env: func(string) (string, bool) { return "", false }}
		return livepoll.Unit(e.Docs, e.Redis, e.Clock, crypt.New("test-encryption-secret-for-e2e-testing-32chars!"), cfg, nil)
	})
}
