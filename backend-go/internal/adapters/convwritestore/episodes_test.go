package convwritestore

import "testing"

func TestEpisodeBuildBucket(t *testing.T) {
	for _, tc := range []struct{ build, first, want string }{
		{" 100 ", "100", "v3_capable"}, {"099", "100", "pre_v3"}, {"0", "100", "unknown"}, {"100", "", "unknown"}, {"1.5", "1", "unknown"},
	} {
		if got := buildBucket(tc.build, tc.first); got != tc.want {
			t.Errorf("build %q first %q got %s", tc.build, tc.first, got)
		}
	}
}
