package appscatalog_test

import (
	"errors"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
)

func TestConfigFromParsesAsPythonDoesAndRefusesWhatIsNotBuilt(t *testing.T) {
	t.Parallel()
	key := strings.Repeat("k", 32)
	cases := []struct {
		name string
		env  appscatalog.Env
		want appscatalog.Config
		err  error
	}{
		{name: "nothing set"},
		{
			name: "reviewers are trimmed and blanks dropped",
			env:  appscatalog.Env{Reviewers: " uid-test-a ,,uid-test-b\n, ", ThumbnailBucket: "bucket-test"},
			want: appscatalog.Config{Reviewers: []string{"uid-test-a", "uid-test-b"}, ThumbnailBucket: "bucket-test"},
		},
		{
			name: "play for everyone",
			env:  appscatalog.Env{AndroidBilling: " Play ", PlayMinBuild: " 700 ", PlayAccountKey: key},
			want: appscatalog.Config{PlayMode: true, PlayMinBuild: 700, PlayAccountKeySet: true},
		},
		{
			name: "a short account key is no key",
			env:  appscatalog.Env{PlayMinBuild: "700", PlayAccountKey: key[:31]},
			want: appscatalog.Config{PlayMinBuild: 700},
		},
		{
			name: "a malformed or zero minimum build is none",
			env:  appscatalog.Env{PlayMinBuild: "7x", PlayAccountKey: key},
			want: appscatalog.Config{PlayAccountKeySet: true},
		},
		{name: "zero minimum build", env: appscatalog.Env{PlayMinBuild: "0", PlayAccountKey: key}, want: appscatalog.Config{PlayAccountKeySet: true}},
		{name: "cohort billing is refused", env: appscatalog.Env{PlayMinBuild: "700", PlayAccountKey: key}, err: appscatalog.ErrPlayCohort},
		{
			name: "cohort billing is refused for any other mode",
			env:  appscatalog.Env{AndroidBilling: "stripe", PlayMinBuild: "700", PlayAccountKey: key}, err: appscatalog.ErrPlayCohort,
		},
		{name: "a plugin transport registration is refused", env: appscatalog.Env{PluginTransport: " {} "}, err: appscatalog.ErrPluginTransportSet},
		{name: "a blank plugin transport is none", env: appscatalog.Env{PluginTransport: "  "}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			got, err := appscatalog.ConfigFrom(tc.env)
			if !errors.Is(err, tc.err) {
				t.Fatalf("error = %v, want %v", err, tc.err)
			}
			if !slices.Equal(got.Reviewers, tc.want.Reviewers) || got.ThumbnailBucket != tc.want.ThumbnailBucket ||
				got.PlayMode != tc.want.PlayMode || got.PlayMinBuild != tc.want.PlayMinBuild ||
				got.PlayAccountKeySet != tc.want.PlayAccountKeySet {
				t.Fatalf("config = %+v, want %+v", got, tc.want)
			}
		})
	}
}
