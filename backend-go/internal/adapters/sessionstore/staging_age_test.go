package sessionstore

import (
	"strings"
	"testing"
	"time"
)

// Evaluate the production SQL at a fixed statement time. Both old cutoffs must
// leave a ten-day copy eligible. At the new cutoff the four-hour margin stays.
func TestStagingAgeAtCutovers(t *testing.T) {
	store, _ := testStore(t)
	end := time.Date(2027, time.February, 28, 0, 0, 0, 0, time.UTC)
	query := "SELECT " + strings.ReplaceAll(copyKept, "statement_timestamp()", "$1::timestamptz") +
		" FROM (SELECT $1::timestamptz - $2::bigint * interval '1 second' AS received_at, $3::bigint AS object_generation) c"
	for _, boundary := range []time.Time{
		time.Date(2027, time.January, 11, 14, 0, 0, 0, time.UTC),
		time.Date(2027, time.January, 27, 0, 0, 0, 0, time.UTC),
		end,
	} {
		for _, delta := range []time.Duration{-time.Microsecond, 0, time.Microsecond} {
			at := boundary.Add(delta)
			maxAge := 7*24*time.Hour - 4*time.Hour
			if at.Before(end) {
				maxAge += 7 * 24 * time.Hour
			}
			for _, age := range []time.Duration{maxAge - time.Second, maxAge, 10 * 24 * time.Hour} {
				for _, gen := range []int64{0, at.Add(-age).UnixMicro()} {
					receivedAge := age
					if gen != 0 {
						receivedAge = 0 // the stored generation takes precedence
					}
					var kept bool
					err := store.pool.QueryRow(t.Context(), query, at, int64(receivedAge/time.Second), gen).Scan(&kept)
					if err != nil || kept != (age < maxAge) {
						t.Fatalf("at %v age %v generation %d: kept=%t err=%v", at, age, gen, kept, err)
					}
				}
			}
		}
	}
}
