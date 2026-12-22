package rules

import "time"

// DayKey buckets an instant by its local calendar date.
func DayKey(instant time.Time, zone *time.Location) string {
	return instant.In(zone).Format(time.DateOnly)
}
