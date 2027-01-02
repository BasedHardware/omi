package apidreplay

import (
	"bytes"
	"testing"
	"testing/cryptotest"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/devtailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/devtail"
	mcpscopes "github.com/BasedHardware/omi/backend-go/internal/api/mcpoauth/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestWave9DeveloperKeyWrites(t *testing.T) {
	replaySerial(t, "testdata/developer-key-writes", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		// Match the recorder's synthetic secret and seeded UUID without changing issuance.
		cryptotest.SetGlobalRandom(t, 7)
		id := uuid.MustParse(mutationID(e))
		uuid.SetRand(bytes.NewReader(id[:]))
		t.Cleanup(func() { uuid.SetRand(nil) })
		store := &devtailstore.Store{Docs: e.Docs, Redis: e.Redis, Clock: e.Clock}
		return devtail.KeyWrites(store, mcpscopes.DefaultScopes(), mcpscopes.SupportedScopes(), mcpscopes.ReadOnlyScopes(), nil)
	}, fixtureFirebase)
}
