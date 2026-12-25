package conversationviews

import (
	"context"
	"net/http"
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
	const all = `{"days":30,"audience":"all_free"}`
	basic := map[string]any{"subscription": map[string]any{"plan": "basic", "status": "active"}}
	paid := map[string]any{"subscription": map[string]any{
		"plan": "unlimited", "status": "active", "current_period_end": listNow.Add(time.Hour).Unix(),
	}}
	old, recent := listNow.AddDate(0, 0, -31), listNow.AddDate(0, 0, -29)
	for _, c := range []struct {
		name    string
		payload string
		on      bool
		user    map[string]any
		created time.Time
		status  int
	}{
		{"free and old", all, true, basic, old, http.StatusPaymentRequired},
		{"free and recent", all, true, basic, recent, http.StatusOK},
		{"paid and old", all, true, paid, old, http.StatusOK},
		{"rule off or control", all, false, basic, old, http.StatusOK},
		{"payload not understood", `{"days":30}`, true, basic, old, http.StatusOK},
		{"lapsed only, never paid", `{"days":30,"audience":"lapsed_pro"}`, true, basic, old, http.StatusOK},
	} {
		f := newListFixture(t, clock.Fixed{T: listNow}, freeHistory(c.payload, c.on))
		if _, err := f.bench.Raw.Doc("users/"+ownerID).Set(t.Context(), c.user); err != nil {
			t.Fatal(err)
		}
		f.capture("note", c.created, map[string]any{"status": "completed"})
		for _, query := range []string{"", poll} {
			res := f.detail("note", query)
			reason := res.Header().Get("X-Omi-Lock-Reason")
			if res.Code != c.status || (reason == "history") != (c.status == http.StatusPaymentRequired) {
				t.Errorf("%s %q: %d reason %q %.200s", c.name, query, res.Code, reason, res.Body)
			}
		}
	}
}
