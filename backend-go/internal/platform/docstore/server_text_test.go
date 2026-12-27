package docstore_test

import (
	"context"
	"errors"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestServerTextOff(t *testing.T) {
	b := open(t)
	project := strings.Split(b.Raw.Doc("users/owner").Path, "/")[1]
	reader, err := docstore.OpenDeletionReader(t.Context(), docstore.Config{Project: project, Emulator: os.Getenv(docstoretest.HostEnv)})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := reader.Close(); err != nil {
			t.Error(err)
		}
	})
	flag := func(stage string, value any) map[string]any {
		return map[string]any{"cohorts": map[string]any{stage: map[string]any{"no-server-text": value, "v3-full-cards": true}}}
	}
	for name, tc := range map[string]struct {
		row    map[string]any
		off    bool
		failed bool
	}{
		"absent":      {},
		"other":       {row: map[string]any{"cohorts": map[string]any{"prod": map[string]any{"v3-full-cards": true}}}},
		"removed":     {row: flag("prod", false)},
		"other-stage": {row: flag("dev", true)},
		"listed":      {row: flag("prod", true), off: true},
		"not-a-flag":  {row: flag("prod", "yes"), failed: true},
	} {
		if tc.row != nil {
			if _, err := b.Raw.Doc("rollout_cohorts/"+name).Set(t.Context(), tc.row); err != nil {
				t.Fatal(err)
			}
		}
		off, err := reader.ServerTextOff(t.Context(), &alive{tenant: name}, "prod")
		if off != tc.off || (err != nil) != tc.failed {
			t.Errorf("%s: off=%v err=%v", name, off, err)
		}
	}
	gone, cancel := context.WithCancel(t.Context())
	cancel()
	if off, err := reader.ServerTextOff(gone, &alive{tenant: "absent"}, "prod"); off || err == nil || errors.Is(err, docstore.ErrPath) {
		t.Errorf("a read that never happened answered off=%v err=%v", off, err)
	}
}
