package dreamcohort

import "testing"

func TestEnabledNeedsTrue(t *testing.T) {
	t.Parallel()
	for value, want := range map[string]bool{" TRUE ": true, "true": true, "": false, "1": false, " YES ": false, "on": false, "other": false} {
		if Enabled(value) != want {
			t.Errorf("Enabled(%q) = %v", value, !want)
		}
	}
}
