package dreamcohort

import "testing"

func TestDefaultOff(t *testing.T) {
	t.Parallel()
	for _, v := range []string{"1", " YES ", "on"} {
		if Enabled(v, "shadow") || !Enabled(v, "serve") {
			t.Errorf("parser for %q", v)
		}
	}
	if !Enabled(" TRUE ", "") || Enabled("", "serve") || Enabled("other", "serve") {
		t.Error("unexpected switch default")
	}
}
