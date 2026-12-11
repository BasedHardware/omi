package entitlementstore

import (
	"cmp"
	"context"
	"fmt"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/entitlements"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func zone(name string) *time.Location {
	// pytz accepts case variants but excludes host-specific names like localtime.
	for canonical := range strings.FieldsSeq(zoneNames) {
		if strings.EqualFold(name, canonical) {
			location, err := time.LoadLocation(canonical)
			if err == nil {
				return location
			}
			break
		}
	}
	return nil
}

// Usage reads the selected calendar period and its history.
func (s *UsageStore) Usage(ctx context.Context, call apix.Call, period, name string, now time.Time) (entitlements.Usage, error) {
	var result entitlements.Usage
	err := read(ctx, s.docs, call, func(tx *docstore.Tx, owner docstore.Ref) error {
		location := zone(name)
		if location == nil {
			var user map[string]any
			if _, err := tx.Get(owner, &user); err != nil {
				return err
			}
			if stored, ok := user["time_zone"].(string); ok {
				location = zone(stored)
			}
		}
		if location == nil {
			location = time.UTC
		}
		var err error
		result, err = hourlyUsage(tx, owner, period, now.In(location))
		return err
	})
	return result, usageError(err)
}

func hourlyUsage(tx *docstore.Tx, owner docstore.Ref, period string, local time.Time) (entitlements.Usage, error) {
	total := entitlements.Stats{}
	buckets := make(map[string]entitlements.Stats)
	result := entitlements.Usage{History: []entitlements.Point{}}
	start, end, queries := usageQueries(period, local)
	for _, filters := range queries {
		query := docstore.GroupScan{Collection: "hourly_usage", Filters: filters, Fields: []string{
			"year", "month", "day", "hour", "transcription_seconds", "words_transcribed",
			"insights_gained", "memories_created", "speech_seconds",
		}}
		err := scan(tx, owner, query, func(row docstore.ScanRow) error {
			key, err := usageBucket(period, local.Location(), start, end, row.Fields)
			if err != nil || key == "" {
				return err
			}
			bucket := buckets[key]
			if err := addUsage(row.Fields, &total, &bucket, period == "monthly" || period == "yearly"); err != nil {
				return err
			}
			buckets[key] = bucket
			return nil
		})
		if err != nil {
			return entitlements.Usage{}, err
		}
	}
	for key, value := range buckets {
		result.History = append(result.History, entitlements.Point{Date: key, Stats: value})
	}
	slices.SortFunc(result.History, func(a, b entitlements.Point) int {
		return cmp.Compare(a.Date, b.Date)
	})
	switch period {
	case "today":
		result.Today = &total
	case "monthly":
		result.Monthly = &total
	case "yearly":
		result.Yearly = &total
	case "all_time":
		result.AllTime = &total
	}
	return result, nil
}

func addUsage(fields map[string]any, total, bucket *entitlements.Stats, includeSpeech bool) error {
	for _, field := range []struct {
		key           string
		total, bucket *int64
	}{
		{"transcription_seconds", &total.Transcription, &bucket.Transcription},
		{"words_transcribed", &total.Words, &bucket.Words},
		{"insights_gained", &total.Insights, &bucket.Insights},
		{"memories_created", &total.Memories, &bucket.Memories},
		{"speech_seconds", &total.Speech, &bucket.Speech},
	} {
		n, ok := metricInt(fields[field.key])
		if !ok {
			return errUsage
		}
		*field.total += n
		if field.key != "speech_seconds" || includeSpeech {
			*field.bucket += n
		}
	}
	return nil
}

func usageBucket(period string, location *time.Location, start, end time.Time, row map[string]any) (string, error) {
	year, yearOK := metricInt(row["year"])
	if period == "all_time" {
		if !yearOK {
			return "", errUsage
		}
		return fmt.Sprintf("%d-01-01", year), nil
	}
	month, monthOK := metricInt(row["month"])
	day, dayOK := metricInt(row["day"])
	rawHour, present := row["hour"]
	hour, hourOK := metricInt(rawHour)
	// Python defaults only an absent hour on today's route. int(None)
	// and int("") fail, unlike the zero fallback for counter values.
	if present && (rawHour == nil || rawHour == "") {
		hourOK = false
	}
	if !yearOK || !monthOK || !dayOK || !hourOK || year < 1 || year > 9999 ||
		month < 1 || month > 12 || day < 1 || day > 31 || hour < 0 || hour > 23 {
		if period == "today" {
			return "", errUsage
		}
		return "", nil
	}
	if !present && period != "today" {
		return "", nil
	}
	at := time.Date(int(year), time.Month(month), int(day), int(hour), 0, 0, 0, time.UTC)
	if at.Day() != int(day) || at.Before(start) || !at.Before(end) {
		return "", nil
	}
	switch period {
	case "today":
		return at.Format("2006-01-02T15:00:00Z"), nil
	case "monthly":
		return at.In(location).Format(time.DateOnly), nil
	default:
		return at.In(location).Format("2006-01") + "-01", nil
	}
}

func usageQueries(period string, local time.Time) (time.Time, time.Time, [][]docstore.Filter) {
	year, month, day := local.Date()
	midnight := time.Date(year, month, day, 0, 0, 0, 0, time.UTC)
	var endWall time.Time
	var main []docstore.Filter
	switch period {
	case "today":
		endWall = midnight.AddDate(0, 0, 1)
	case "monthly":
		midnight = midnight.AddDate(0, 0, 1-day)
		endWall = midnight.AddDate(0, 1, 0)
		main = dateFilters(midnight, 2)
	case "yearly":
		midnight = time.Date(year, time.January, 1, 0, 0, 0, 0, time.UTC)
		endWall = midnight.AddDate(1, 0, 0)
		main = dateFilters(midnight, 1)
	default:
		return time.Time{}, time.Time{}, [][]docstore.Filter{nil}
	}
	start, end := localBoundary(midnight, local.Location()), localBoundary(endWall, local.Location())
	var queries [][]docstore.Filter
	if period == "today" {
		for day := start.Truncate(24 * time.Hour); day.Before(end); day = day.AddDate(0, 0, 1) {
			queries = append(queries, dateFilters(day, 3))
		}
	} else {
		queries = append(queries, main)
		first := start.Truncate(24 * time.Hour)
		last := end.Add(-time.Nanosecond).Truncate(24 * time.Hour)
		for i, boundary := range []time.Time{first, last} {
			if boundary.Year() == year && (period == "yearly" || boundary.Month() == month) {
				continue
			}
			if i == 0 || !boundary.Equal(first) {
				queries = append(queries, dateFilters(boundary, 3))
			}
		}
	}
	return start, end, queries
}

func dateFilters(at time.Time, fields int) []docstore.Filter {
	return []docstore.Filter{
		{Field: "year", Operator: "==", Value: at.Year()},
		{Field: "month", Operator: "==", Value: int(at.Month())},
		{Field: "day", Operator: "==", Value: at.Day()},
	}[:fields]
}

// localBoundary intersects each nearby offset interval with the requested
// wall time. In a fold it takes the first occurrence; in a gap it takes the
// first valid instant after midnight.
func localBoundary(wall time.Time, location *time.Location) time.Time {
	for cursor := wall.Add(-48 * time.Hour); ; {
		_, offset := cursor.In(location).Zone()
		_, until := cursor.In(location).ZoneBounds()
		candidate := wall.Add(-time.Duration(offset) * time.Second)
		if candidate.Before(cursor) {
			candidate = cursor
		}
		if until.IsZero() || candidate.Before(until) || !until.After(cursor) {
			return candidate.UTC()
		}
		cursor = until
	}
}
