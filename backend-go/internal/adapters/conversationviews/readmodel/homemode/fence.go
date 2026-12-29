package homemode

import (
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// writerFence is home_visibility_index.writer_fence: Python 3.11's
// datetime.fromisoformat(raw.replace('Z', '+00:00')) on the stripped value, kept only when it
// carries an offset. The date follows CPython 3.11's Lib/datetime.py
// (_find_isoformat_datetime_separator, _parse_isoformat_date, _isoweek_to_gregorian) with the
// C module's strict digits; the time follows the C module (Modules/_datetimemodule.c), which
// is what the interpreter runs and is looser than the pure-Python one.
// testdata/oracle_config.json checks it against the backend's interpreter.
func writerFence(raw string) (time.Time, bool) {
	at, offset, aware, ok := pyvalue.ISOFields(strings.TrimSpace(raw))
	if !ok || !aware {
		return time.Time{}, false
	}
	return at.Add(-offset), true
}
