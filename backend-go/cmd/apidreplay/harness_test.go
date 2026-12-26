package apidreplay

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/userstailstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestDevHarness(t *testing.T) {
	replay(t, "testdata/dev-harness", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		stage := e.Variables["OMI_ENV_STAGE"]
		root := t.TempDir()
		const manifest = "manifests/canonical-auth-uids.json"
		b, err := os.ReadFile("../../parity/port_goldens/harness/" + manifest)
		if err != nil {
			t.Fatal(err)
		}
		if err = os.Mkdir(filepath.Join(root, "manifests"), 0700); err != nil {
			t.Fatal(err)
		}
		if err = os.WriteFile(filepath.Join(root, manifest), renameOwner(b, e.UID), 0600); err != nil {
			t.Fatal(err)
		}
		return userstail.HarnessUnit(stage, userstailstore.Store{Docs: e.Docs, Stage: stage, HarnessRoot: root}, e.Clock)
	})
}
