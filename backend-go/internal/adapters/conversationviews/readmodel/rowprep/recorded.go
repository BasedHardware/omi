package rowprep

import (
	"fmt"
	"maps"
	"math"
	"strings"
	"time"
)

// Recorded time: database/conversation_recorded_time.hydrate over
// utils/conversations/recorded_time.conversation_span. A read derives the recording's span in
// memory and never writes it back. Python datetimes hold microseconds, so every comparison and
// every derived time here runs on microseconds; a stored time passes through unchanged.

// hydrate is {**data, **span_fields(data)}.
func hydrate(data map[string]any) error {
	span, err := conversationSpan(data)
	if err != nil {
		return err
	}
	maps.Copy(data, span)
	return nil
}

// conversationSpan is conversation_span(row).model_dump(), or no fields where it returns None.
func conversationSpan(row map[string]any) (map[string]any, error) {
	start, end := utcTime(row["recorded_start"]), utcTime(row["recorded_end"])
	arrival := utcTime(row["arrival_at"])
	if arrival == nil {
		arrival = utcTime(row["processing_admitted_at"])
	}
	if arrival == nil {
		arrival = utcTime(row["created_at"])
	}
	if start != nil && end != nil && !micros(*end).Before(micros(*start)) {
		clock, err := recordedClock(row["clock"])
		if err != nil {
			return nil, err
		}
		return spanFields(*start, *end, arrival, clock), nil
	}
	if row["recorded_start"] != nil || row["recorded_end"] != nil {
		return map[string]any{}, nil
	}
	origin := utcTime(row["started_at"])
	segments := normalizedSegments(row)
	placed := recordedSpan(origin, segments)
	if origin == nil {
		return map[string]any{}, nil
	}
	live, err := liveRecording(row)
	if err != nil {
		return nil, err
	}
	var finish *time.Time
	for _, candidate := range []*time.Time{syncRecordedEnd(row, placed), utcTime(row["last_speech_at"])} {
		if candidate != nil && (finish == nil || micros(*candidate).After(micros(*finish))) {
			finish = candidate
		}
	}
	if finish == nil && !live && len(segments) == 0 {
		finish = utcTime(row["finished_at"])
	}
	begin := *origin
	if placed != nil {
		begin = placed[0]
	}
	if finish == nil || !micros(*finish).After(micros(begin)) {
		finish = &begin
	}
	return spanFields(begin, *finish, arrival, "legacy"), nil
}

func spanFields(start, end time.Time, arrival *time.Time, clock string) map[string]any {
	fields := map[string]any{"recorded_start": start, "recorded_end": end, "arrival_at": nil, "clock": clock}
	if arrival != nil {
		fields["arrival_at"] = *arrival
	}
	return fields
}

// recordedClock validates row.get('clock') or RecordedClock.legacy as the RecordedClock enum;
// Pydantic raises on any other value.
func recordedClock(v any) (string, error) {
	if !truthy(v) {
		return "legacy", nil
	}
	s, _ := v.(string)
	switch s {
	case "device", "estimated_device", "frame", "live_capture", "imported", "legacy":
		return s, nil
	}
	return "", fmt.Errorf("rowprep: recorded clock %v: %w", v, errPython)
}

// liveRecording is the live test: a live sync target, an audio timeline, live capture
// evidence or an in-progress row. A truthy capture_evidence that is not a map raises.
func liveRecording(row map[string]any) (bool, error) {
	if truthy(row["sync_live_target"]) || truthy(row["audio_timeline"]) {
		return true, nil
	}
	evidence, err := mapping(row["capture_evidence"])
	if err != nil {
		return false, err
	}
	return equal(evidence["origin"], "live") || equal(row["status"], "in_progress"), nil
}

// syncRecordedEnd is sync_recorded_end: a sync intake receipt proves the audio's end.
func syncRecordedEnd(row map[string]any, placed *[2]time.Time) *time.Time {
	end := row["sync_recorded_end_at"]
	if _, ok := end.(time.Time); !ok && truthy(row["sync_content_revision"]) && !truthy(row["sync_live_target"]) {
		end = row["finished_at"]
	}
	if t, ok := end.(time.Time); ok {
		return &t
	}
	if placed != nil {
		return &placed[1]
	}
	return nil
}

// normalizedSegments is _normalized_segments: the list's items, a non-map item reading as a
// segment with no position.
func normalizedSegments(row map[string]any) []map[string]any {
	list, _ := row[fieldSegments].([]any)
	out := make([]map[string]any, len(list))
	for i, item := range list {
		if m, ok := item.(map[string]any); ok {
			out[i] = m
		} else {
			out[i] = map[string]any{}
		}
	}
	return out
}

// recordedSpan is recorded_span: the origin plus the earliest start and latest end any placed
// segment proves.
func recordedSpan(origin *time.Time, segments []map[string]any) *[2]time.Time {
	if origin == nil {
		return nil
	}
	lo, hi, found := 0.0, 0.0, false
	for _, segment := range segments {
		if equal(segment["audio_alignment"], "unplaced") {
			continue
		}
		start, ok1 := realNumber(segment["start"])
		end, ok2 := realNumber(segment["end"])
		if !ok1 || !ok2 || math.IsInf(start, 0) || math.IsInf(end, 0) || math.IsNaN(start) || math.IsNaN(end) ||
			!(end > start) {
			continue
		}
		if !found || start < lo {
			lo = start
		}
		if !found || end > hi {
			hi = end
		}
		found = true
	}
	if !found {
		return nil
	}
	first, ok1 := addSeconds(*origin, lo)
	last, ok2 := addSeconds(*origin, hi)
	if !ok1 || !ok2 {
		return nil
	}
	return &[2]time.Time{first, last}
}

// addSeconds is datetime + timedelta(seconds=f): the fraction rounds half-even to microseconds,
// the origin's sub-microsecond part is dropped, and a result outside years 1..9999 overflows.
func addSeconds(origin time.Time, f float64) (time.Time, bool) {
	return posix(micros(origin).Unix(), micros(origin).Nanosecond(), f)
}

// posix is base seconds and nanoseconds plus f seconds, split as Python splits a float
// timestamp: modf, then the fraction rounded half-even to microseconds.
func posix(base int64, nanos int, f float64) (time.Time, bool) {
	whole, frac := math.Modf(f)
	if math.Abs(whole) > 1e12 {
		return time.Time{}, false
	}
	us := math.RoundToEven(frac * 1e6)
	return inRange(time.Unix(base+int64(whole), int64(nanos)+int64(us)*int64(time.Microsecond)).UTC())
}

func inRange(t time.Time) (time.Time, bool) {
	if y := t.UTC().Year(); y < 1 || y > 9999 {
		return time.Time{}, false
	}
	return t, true
}

// utcTime is lifecycle_clocks.utc: a datetime in UTC (naive read as UTC), a finite POSIX
// timestamp, or an ISO 8601 string; anything else, or out of range, is None.
func utcTime(v any) *time.Time {
	switch x := v.(type) {
	case time.Time:
		t := x.UTC()
		return &t
	case string:
		t, ok := fromISOFormat(strings.Replace(x, "Z", "+00:00", 1))
		if !ok {
			return nil
		}
		return &t
	}
	f, ok := realNumber(v)
	if !ok || math.IsInf(f, 0) || math.IsNaN(f) {
		return nil
	}
	t, ok := posix(0, 0, f)
	if !ok {
		return nil
	}
	return &t
}

// fromISOFormat is datetime.fromisoformat for the forms a stored time takes: a date, or a date
// and time with optional fraction (cut to microseconds) and UTC offset. Naive reads as UTC.
func fromISOFormat(s string) (time.Time, bool) {
	if len(s) > 10 && (s[10] == 'T' || s[10] == ' ') {
		s = s[:10] + "T" + s[11:]
	}
	for _, layout := range []string{
		"2006-01-02T15:04:05.999999999-07:00", "2006-01-02T15:04:05.999999999-0700",
		"2006-01-02T15:04:05.999999999", "2006-01-02T15:04-07:00", "2006-01-02T15:04",
		"2006-01-02T15-07:00", "2006-01-02T15", "2006-01-02",
	} {
		if t, err := time.Parse(layout, s); err == nil {
			return inRange(t.Truncate(time.Microsecond).UTC())
		}
	}
	return time.Time{}, false
}
