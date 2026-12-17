package pagefill

import (
	"testing"
	"time"
)

// Scout reads the stored flags with Python's bool(), as _Scout.hidden does.
func TestScoutIsPythonTruthiness(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name                        string
		row                         map[string]any
		includeRecordings, hideHome bool
		hidden                      bool
	}{
		{"quarantine", map[string]any{"pre_pairing_quarantined": true}, true, false, true},
		{"reason", map[string]any{"home_hidden_reason": "pre_account_untrusted_capture"}, true, false, true},
		{"not a boolean", map[string]any{"pre_pairing_quarantined": "true"}, true, false, false},
		{"plain row", map[string]any{"created_at": time.Unix(0, 0)}, false, true, false},
		{"recording", map[string]any{"recording": true}, false, false, true},
		{"recording included", map[string]any{"recording": true}, true, false, false},
		{"recording as 1", map[string]any{"recording": int64(1)}, false, false, true},
		{"recording as 0", map[string]any{"recording": int64(0)}, false, false, false},
		{"home_hidden on Home", map[string]any{"home_hidden": true}, true, true, true},
		{"home_hidden off Home", map[string]any{"home_hidden": true}, true, false, false},
		{"deleted string", map[string]any{"deleted": "yes"}, true, false, true},
		{"deleted empty string", map[string]any{"deleted": ""}, true, false, false},
		{"deleted timestamp", map[string]any{"deleted": time.Unix(0, 0)}, true, false, true},
		{"deleted null", map[string]any{"deleted": nil}, true, false, false},
		{"deleted empty map", map[string]any{"deleted": map[string]any{}}, true, false, false},
	} {
		if got := Scout(c.includeRecordings, c.hideHome)(c.row); got != c.hidden {
			t.Errorf("%s: Scout says hidden %v, Python %v", c.name, got, c.hidden)
		}
	}
}
