package sessionstore

import (
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strings"
	"testing"
)

// The bucket's age rule moves, and its limit is copyKept alone. A second limit would keep the old one
// for some audio, or open audio that the bucket is about to delete.
func TestNoQueryHasAnAgeLimitOfItsOwn(t *testing.T) {
	for name, query := range map[string]string{
		"expired": expiredSQL, "old behind": oldBehindSQL, "covered": coveredSQL, "unproven": unprovenSQL,
		"due": coverDueSQL, "interrupted": interrupted,
	} {
		if !strings.Contains(query, copyKept) {
			t.Errorf("%s does not use copyKept", name)
		}
	}
	files, err := filepath.Glob("*.go")
	if err != nil || len(files) == 0 {
		t.Fatal(files, err)
	}
	limit := regexp.MustCompile(`interval '\d+ days \d+ hours'|'20\d\d-\d\d-\d\d`)
	for _, file := range files {
		if strings.HasSuffix(file, "_test.go") {
			continue
		}
		source, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if found := limit.FindString(strings.ReplaceAll(string(source), copyKept, "")); found != "" {
			t.Errorf("%s has a limit of its own: %s", file, found)
		}
	}
}

// Whatever copyKept says today, a release and the owner list change over exactly there.
func TestExpiredAudioClosesWhereCopyKeptEnds(t *testing.T) {
	f := newCoverFixture(t)
	admitRecording(t, f.Store, "owner", 1000, 40)
	f.expire("owner")
	last := f.one(`SELECT max(m) FROM generate_series(1,60*24*60) m, LATERAL (SELECT statement_timestamp() AS received_at,
		(extract(epoch FROM statement_timestamp()-m*interval '1 minute')*1000000)::bigint AS object_generation) c WHERE ` + copyKept)
	for name, tc := range map[string]struct {
		minutes float64
		kept    bool
	}{"before": {last - 5, true}, "after": {last + 5, false}} {
		t.Run(name, func(t *testing.T) {
			f.t = t
			f.exec(`UPDATE session_chunks SET object_generation=(extract(epoch FROM clock_timestamp()-$1::float8*interval '1 minute')*1000000)::bigint`, tc.minutes)
			if owners := f.due(); slices.Equal(owners, []string{"owner"}) != tc.kept {
				t.Errorf("due = %v", owners)
			}
			for _, automatic := range []bool{true, false} {
				f.automatic, f.bucket.held = automatic, false
				if got := f.release(name, fullCover, true); got.Reopened == 1 != tc.kept {
					t.Errorf("without a hold, automatic %t = %+v", automatic, got)
				}
				f.bucket.held = true
				if got := f.release(name, fullCover, true); got.Reopened == 1 != (tc.kept || !automatic) {
					t.Errorf("under a hold, automatic %t = %+v", automatic, got)
				}
			}
		})
	}
}
