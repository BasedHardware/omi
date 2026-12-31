package conversationviews

import (
	"context"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func freeHistory(payload string, on bool) func(*ListConfig) {
	return func(c *ListConfig) {
		c.FreeHistory = func(context.Context, apix.Call) (string, bool) { return payload, on }
	}
}

// A free account's old conversation answers Python's 402 with the reason header, on both
// detail shapes; the same row answers as before for everyone the rule does not reach.
func TestDetailFreeHistory(t *testing.T) {
	t.Parallel()
	const all = `{"days":30,"audience":"all_free","stage":"hide","starts_on":"2026-12-01","min_version":{"ios":"1.0.700"}}`
	told := listNow.AddDate(0, 0, -7)
	basic := map[string]any{
		"subscription":           map[string]any{"plan": "basic", "status": "active"},
		"free_history_notice_at": told,
		"free_history_starts_at": told,
	}
	paid := map[string]any{
		"subscription": map[string]any{
			"plan": "unlimited", "status": "active", "current_period_end": listNow.Add(time.Hour).Unix(),
		},
		"free_history_notice_at": told,
		"free_history_starts_at": told,
	}
	untold := map[string]any{"subscription": basic["subscription"]}
	app := func(version string) http.Header {
		return http.Header{"X-App-Platform": {"ios"}, "X-App-Version": {version}}
	}
	old, recent := listNow.AddDate(0, 0, -31), listNow.AddDate(0, 0, -29)
	for _, c := range []struct {
		name    string
		payload string
		on      bool
		user    map[string]any
		created time.Time
		headers http.Header
		device  string // newest version among the owner's devices; every one of them also has an older device
		status  int
	}{
		{"free and old", all, true, basic, old, nil, "1.0.700+1", http.StatusPaymentRequired},
		{"free and recent", all, true, basic, recent, nil, "1.0.700+1", http.StatusOK},
		{"paid and old", all, true, paid, old, nil, "1.0.700+1", http.StatusOK},
		{"rule off or control", all, false, basic, old, nil, "1.0.700+1", http.StatusOK},
		{"no minimum version", `{"days":30,"audience":"all_free","stage":"hide","starts_on":"2026-12-01"}`, true, basic, old, nil, "1.0.700+1", http.StatusOK},
		{"lapsed only, never paid", `{"days":30,"audience":"lapsed_pro","stage":"hide","starts_on":"2026-12-01","min_version":{"ios":"1.0.700"}}`, true, basic, old, nil, "1.0.700+1", http.StatusOK},
		{"new enough app", all, true, basic, old, app("1.0.700+1"), "", http.StatusPaymentRequired},
		{"older app", all, true, basic, old, app("1.0.699+9"), "", http.StatusOK},
		{"app without a version", all, true, basic, old, app(""), "", http.StatusOK},
		{"notice stage only", strings.Replace(all, "hide", "notice", 1), true, basic, old, app("1.0.700+1"), "", http.StatusOK},
		{"not told yet", all, true, untold, old, app("1.0.700+1"), "", http.StatusOK},
		{"web, owner's app is older", all, true, basic, old, nil, "1.0.699+9", http.StatusOK},
		{"web, owner's app is unknown", all, true, basic, old, nil, "", http.StatusOK},
	} {
		f := newListFixture(t, clock.Fixed{T: listNow}, freeHistory(c.payload, c.on))
		if _, err := f.bench.Raw.Doc("users/"+ownerID).Set(t.Context(), c.user); err != nil {
			t.Fatal(err)
		}
		if c.device != "" {
			f.seed("client_devices/ios_00000000", map[string]any{"platform": "ios", "app_version": "1.0.1+1"})
			f.seed("client_devices/ios_11111111", map[string]any{"platform": "ios", "app_version": c.device})
			f.seed("client_devices/web_22222222", map[string]any{"platform": "web"})
		}
		f.capture("note", c.created, map[string]any{"status": "completed"})
		for _, route := range []struct{ path, query string }{{"note", ""}, {"note", poll}, {"note/photos", ""}, {"note/transcripts", ""}} {
			res := f.detail(route.path, route.query, c.headers)
			reason := res.Header().Get("X-Omi-Lock-Reason")
			if res.Code != c.status || (reason == "history") != (c.status == http.StatusPaymentRequired) {
				t.Errorf("%s %q: %d reason %q %.200s", c.name, route.path+route.query, res.Code, reason, res.Body)
			}
		}
	}
}
