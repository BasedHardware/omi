package usercontent

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// macOS keeps an unsent day and retries it, so the window reaches back a year and only two
// days ahead. The year floor still refuses non-Gregorian date keys.
func TestDecodeUsageDateWindow(t *testing.T) {
	t.Parallel()
	now := time.Date(2026, 12, 22, 12, 0, 0, 0, time.UTC)
	for date, want := range map[string]bool{
		"2026-12-24": true, "2026-12-25": false, "2026-12-10": true,
		"2025-12-22": true, "2025-12-21": false, "2569-12-22": false, "0008-12-22": false,
	} {
		body := `{"date":"` + date + `","timezone":"UTC","client_device_id":"device","watching_seconds":1,` +
			`"listening_seconds":1,"proactive_cards_shown":1,"proactive_cards_acted":1,"ptt_turns":1}`
		if _, fail := decodeUsage(apix.Input{Body: []byte(body)}, now); (fail == nil) != want {
			t.Errorf("%s: accepted=%v, want %v", date, fail == nil, want)
		}
	}
}
