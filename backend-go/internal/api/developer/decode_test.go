package developer

import "testing"

// Screen activity dates parse as datetime.strptime(value, "%Y-%m-%d") does
// (utils/mcp_data.py:15-26); want is CPython 3's result, "" for its ValueError.
func TestScreenDateIsStrptime(t *testing.T) {
	for _, tc := range []struct{ in, want string }{
		{"2026-1-2", "2026-01-02"},
		{"2026-01-02", "2026-01-02"},
		{"2026-1-02", "2026-01-02"},
		{"2026-01- 2", "2026-01-02"},
		{"2026-1-31", "2026-01-31"},
		{"0001-01-01", "0001-01-01"},
		{"２０２６-01-02", "2026-01-02"},
		{"2026-01-1٣", "2026-01-13"},
		{"𝟐𝟎𝟐𝟔-12-31", "2026-12-31"},
		{"2024-2-29", "2024-02-29"},
		{"2026- 1- 2", ""},
		{"2026-02-30", ""},
		{"2023-2-29", ""},
		{"0000-01-01", ""},
		{"2026-01-02 ", ""},
		{" 2026-01-02", ""},
		{"2026-001-02", ""},
		{"26-01-02", ""},
		{"+2026-01-02", ""},
		{"2026-13-01", ""},
		{"2026-01-2x", ""},
		{"2026-0-1", ""},
		{"2026-01-310", ""},
		{"2026-01-00", ""},
		{"2026/01/02", ""},
		{"2026-01-02T00:00:00", ""},
	} {
		at, refusal := screenDate(&tc.in, "start_date")
		got := ""
		if refusal == nil {
			got = at.Format("2006-01-02")
			if at.Location().String() != "UTC" || at.Hour() != 0 {
				t.Errorf("%q: %v, want UTC midnight", tc.in, at)
			}
		}
		if got != tc.want {
			t.Errorf("%q: %q, want %q", tc.in, got, tc.want)
		}
	}
}
