package telemetry

import (
	"maps"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
)

// TestAppsReceiveDeclaredAnnouncementFields holds every announcement route an app calls to its declared fields. The
// administrators' list still returns the stored record.
func TestAppsReceiveDeclaredAnnouncementFields(t *testing.T) {
	t.Parallel()
	const caller = testUID
	stored := func(kind string) rules.Announcement {
		a := liveAnnouncement("a-1")
		version := "1.0.5"
		a.Type, a.AppVersion = kind, &version
		a.Targeting = &rules.Targeting{Trigger: rules.TriggerImmediate, Platforms: []string{"ios"}, TestUIDs: []string{caller, "other"}}
		a.Content = map[string]any{
			"title": "t", "body": "b", "image_url": "i", "internal": "no", "starts_on": "2026-12-26", "days": 30,
			"cta":     map[string]any{"text": "go", "action": "a", "internal": "no"},
			"steps":   []any{map[string]any{"title": "s", "description": "d", "highlight_text": "h", "internal": "no"}, "no"},
			"changes": []any{map[string]any{"title": "c", "description": "d", "icon": "x", "internal": "no"}},
		}
		return a
	}
	const content = `{"body":"b","changes":[{"description":"d","icon":"x","title":"c"}],"cta":{"action":"a","text":"go"},` +
		`"days":30,"image_url":"i","starts_on":"2026-12-26","steps":[{"description":"d","highlight_text":"h","title":"s"}],"title":"t"}`
	const targeting = `{"app_version_max":null,"app_version_min":null,"device_models":null,"firmware_version_max":null,` +
		`"firmware_version_min":null,"platforms":["ios"],"test_uids":null,"trigger":"immediate"}`
	fields := []string{
		"active", "app_version", "content", "created_at", "device_models", "display", "expires_at", "firmware_version", "id",
		"targeting", "type",
	}
	version := map[string][]string{"version": {"1.0.5"}, "version_type": {"app"}}
	for _, c := range []struct {
		req  request
		kind string
	}{
		{request{method: "GET", path: "/v1/announcements/general"}, rules.AnnouncementGeneral},
		{request{method: "GET", path: "/v1/announcements/changelogs"}, rules.AnnouncementChangelog},
		{request{method: "GET", path: "/v1/announcements/features", query: version}, rules.AnnouncementFeature},
		{pendingRequest(), rules.AnnouncementGeneral},
	} {
		got := serve(t, newUnit(t, &recorder{active: []rules.Announcement{stored(c.kind)}}), c.req)
		items := as[[]map[string]any](got.body)
		if len(items) != 1 {
			t.Fatalf("%s: got status %d and %d items, want one", c.req.path, got.status, len(items))
		}
		if keys := slices.Sorted(maps.Keys(items[0])); !slices.Equal(keys, fields) {
			t.Errorf("%s: fields %v", c.req.path, keys)
		}
		if g := plainJSON(t, items[0]["content"]); g != content {
			t.Errorf("%s: content %s", c.req.path, g)
		}
		if g := plainJSON(t, items[0]["targeting"]); g != targeting {
			t.Errorf("%s: targeting %s", c.req.path, g)
		}
	}
	admin := serve(t, newUnit(t, &recorder{active: []rules.Announcement{stored(rules.AnnouncementGeneral)}}), request{method: "GET", path: "/v1/announcements/all"})
	item := as[[]map[string]any](admin.body)[0]
	if as[map[string]any](item["targeting"])["test_uids"] == nil || as[map[string]any](item["content"])["internal"] == nil {
		t.Error("the administrators' list lost a stored field")
	}
}
