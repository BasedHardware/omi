// Custody exclusions take precedence over paywall and archive options.
package rules

import "testing"

func TestDetailAccess(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name    string
		row     Access
		archive bool
		want    Verdict
	}{
		{name: "legacy status defaults to completed", want: Visible},
		{name: "deleted locked row is missing", row: Access{Deleted: true, Locked: true}, want: Missing},
		{name: "recording is missing even with archive", row: Access{Recording: true}, archive: true, want: Missing},
		{name: "failed row is missing", row: Access{Status: "failed"}, want: Missing},
		{name: "locked completed row is gated", row: Access{Status: "completed", Locked: true}, want: Locked},
		{name: "discarded row can be opened explicitly", row: Access{Discarded: true}, archive: true, want: Visible},
		{name: "discarded row can be excluded", row: Access{Discarded: true}, want: Missing},
		{name: "finalization needs the hold projection", row: Access{Status: "processing"}, want: Unsupported},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			if got := Detail(tc.row, tc.archive); got != tc.want {
				t.Errorf("detail verdict = %v, want %v", got, tc.want)
			}
		})
	}
}
