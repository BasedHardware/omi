package appsstore_test

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
)

func TestInstallAppAppliesTheTesterAllowlistPerApp(t *testing.T) {
	t.Parallel()
	b := open(t)
	listed, unlisted := b.uid("listed"), b.uid("unlisted")
	private := b.app("private", func(f map[string]any) { f["private"], f["approved"] = true, false })
	public := b.app("public", nil)
	drafted := b.app("drafted", func(f map[string]any) { f["has_draft"], f["draft_revision"] = true, 1 })
	b.put("marketplace_drafts", drafted, map[string]any{
		"app_id": drafted, "uid": b.uid("owner"), "revision": 1, "status": "under-review",
		"fields": map[string]any{"name": "Candidate"},
	})
	b.put("testers", listed, map[string]any{"apps": []any{private, public, drafted}})
	b.put("testers", unlisted, map[string]any{"apps": []any{"another"}})

	if _, _, err := b.store.InstallApp(t.Context(), b.call(unlisted), private); !errors.Is(err, appscatalog.ErrAppMissing) {
		t.Fatalf("a tester of another app cannot preview: %v", err)
	}
	if _, counted, err := b.store.InstallApp(t.Context(), b.call(listed), private); err != nil || counted {
		t.Fatalf("listed private install = %v, %v", counted, err)
	}
	for _, c := range []struct {
		uid, app, name string
		counted        bool
	}{
		{listed, public, "App public", false},
		{unlisted, public, "App public", true},
		{listed, drafted, "Candidate", false},
		{unlisted, drafted, "App drafted", true},
	} {
		app, counted, err := b.store.InstallApp(t.Context(), b.call(c.uid), c.app)
		if err != nil || app.Name != c.name || counted != c.counted {
			t.Fatalf("install %s by %s = %q, %v, %v", c.app, c.uid, app.Name, counted, err)
		}
	}
}
