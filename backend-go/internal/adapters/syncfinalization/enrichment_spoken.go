package syncfinalization

import (
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode"

	"golang.org/x/text/cases"
	"golang.org/x/text/unicode/norm"
)

// Mirror of backend/utils/conversations/spoken_due.py, which holds the rule for
// each phrase. testdata/enrichment_spoken.json carries the Python answers.
const (
	oldRecording = 72 * time.Hour
	dayOnly      = "day_only"
	saidPrefix   = "said:"
)

// TaskOutcome is a closed reason a model answer was dropped or changed.
type TaskOutcome string

// The names match TaskDropReason and TaskChangeReason in Python.
const (
	DroppedMalformed    TaskOutcome = "malformed"
	DroppedNotReminder  TaskOutcome = "not_a_reminder"
	ChangedNotQuoted    TaskOutcome = "date_not_quoted"
	ChangedUnreadable   TaskOutcome = "date_unreadable"
	ChangedNoClock      TaskOutcome = "date_no_clock"
	ChangedDatePast     TaskOutcome = "date_past"
	ChangedOldRecording TaskOutcome = "date_old_recording"
	ChangedReminder     TaskOutcome = "reminder_as_task"
)

// Dropped reports whether the task was left out rather than kept with a change.
func (o TaskOutcome) Dropped() bool { return o == DroppedMalformed || o == DroppedNotReminder }

type spokenClock struct {
	transcript      string
	start, end      time.Time
	capture, person *time.Location
	starts          map[string]float64
	now             time.Time
	count           func(TaskOutcome)
}

func (c spokenClock) counted(o TaskOutcome) {
	if o != "" && c.count != nil {
		c.count(o)
	}
}

func (n TextNotes) spokenClock(turns []turn, now time.Time) spokenClock {
	c := spokenClock{start: n.StartedAt, end: n.EndedAt, now: now, count: n.Count, starts: map[string]float64{}}
	if !n.RecordedStart.IsZero() {
		c.start = n.RecordedStart
	}
	c.person = zoneNamed(n.Timezone)
	c.capture = zoneNamed(n.CaptureTimezone)
	if c.capture == nil {
		c.capture = c.person
	}
	texts := make([]string, 0, len(turns))
	for _, t := range turns {
		texts = append(texts, t.Text)
		if t.Start != nil {
			c.starts[t.ID] = *t.Start
		}
	}
	c.transcript = normalizedWords(turnHeader.ReplaceAllString(strings.Join(texts, "\n\n"), " "))
	return c
}

func zoneNamed(name string) *time.Location {
	zone, err := time.LoadLocation(name)
	if err != nil || name == "" || name == "Local" {
		return nil
	}
	return zone
}

func normalizedWords(text string) string {
	fold := cases.Fold().String(norm.NFKC.String(text))
	fold = strings.NewReplacer("\u0307", "", "\u0131", "i").Replace(fold)
	return strings.Join(strings.FieldsFunc(fold, func(r rune) bool {
		return !unicode.IsLetter(r) && !unicode.IsNumber(r) && !unicode.IsMark(r)
	}), " ")
}

// wasSaid needs whole words in Latin, Greek and Cyrillic. Other scripts attach
// particles or use no spaces, so any run of two or more characters counts.
func wasSaid(words, transcript string) bool {
	quoted := normalizedWords(words)
	if strings.IndexFunc(quoted, func(r rune) bool {
		return unicode.IsLetter(r) && r >= 0x530 && (r < 0x1e00 || r > 0x1eff)
	}) < 0 {
		return quoted != "" && strings.Contains(" "+transcript+" ", " "+quoted+" ")
	}
	quoted = strings.ReplaceAll(quoted, " ", "")
	return len([]rune(quoted)) > 1 && strings.Contains(strings.ReplaceAll(transcript, " ", ""), quoted)
}

// resolve returns the saved due record, or nil when the answer carries no date.
// The task is always kept; only its date can be reduced or removed.
func (c spokenClock) resolve(token, words string, ids []string) map[string]any {
	token = strings.TrimSpace(token)
	if token == "" {
		return nil
	}
	token, words = firstRunes(token, 100), firstRunes(words, 512)
	if !wasSaid(words, c.transcript) {
		c.counted(ChangedNotQuoted)
		return nil
	}
	due := emptyDue()
	due["kind"], due["expression"] = "unresolved", words
	if c.start.IsZero() || c.capture == nil {
		c.counted(ChangedNoClock)
		due["reason"] = "no_clock"
		return due
	}
	first := 0.0
	for _, id := range ids {
		first = max(first, c.starts[id])
	}
	said := c.start.Add(time.Duration(math.RoundToEven(first*1e6)) * time.Microsecond)
	token = strings.Join(strings.Fields(strings.ReplaceAll(cases.Fold().String(token), "_", " ")), " ")
	instant, ours := c.instant(token, said)
	if year := instant.UTC().Year(); instant.IsZero() || year < 1 || year > 9999 {
		c.counted(ChangedUnreadable)
		due["reason"] = "unreadable"
		return due
	}
	due["kind"], due["instant"], due["timezone"] = "instant", instant.UTC(), c.capture.String()
	if ours {
		due["timezone"], due["reason"] = c.person.String(), dayOnly
	}
	return c.settle(due)
}

// settle takes the reminder off a day that is over or a recording that is old.
func (c spokenClock) settle(due map[string]any) map[string]any {
	instant, ok := due["instant"].(time.Time)
	name, valid := due["timezone"].(string)
	zone := zoneNamed(name)
	if !ok || !valid || zone == nil {
		return due
	}
	ended := c.end
	if ended.IsZero() {
		ended = c.start
	}
	day := calendarDay(instant.In(zone))
	past := day.Before(calendarDay(c.now.In(zone)))
	if !past && c.now.Sub(ended) <= oldRecording {
		if due["reason"] == dayOnly {
			due["instant"] = remindDay(day, zone, c.now)
		}
		return due
	}
	reason := ChangedOldRecording
	if past {
		reason = ChangedDatePast
	}
	c.counted(reason)
	due["kind"], due["date"], due["instant"], due["reason"] = "date", day.Format(time.DateOnly), nil, nil
	return due
}

var (
	turnHeader = regexp.MustCompile(`\[[^\]\n]{1,120}\]|` + wakeMarker)
	spokenHour = regexp.MustCompile(`^(?:(.+?) |(.*?\d)t)(\d{1,2}:\d{2})(?::\d{2}(?:\.\d+)?)?\s*(z|[+-]\d{2}:?\d{2})?$`)
	spokenIn   = regexp.MustCompile(`^in (\d{1,3}) (minute|hour|day|week|month)s?$`)
	spokenWeek = regexp.MustCompile(`^(next week )?(?:next )?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)$`)
)

func (c spokenClock) instant(token string, said time.Time) (time.Time, bool) {
	phrase, hour, offset := token, "", ""
	if m := spokenHour.FindStringSubmatch(token); m != nil {
		phrase, hour, offset = m[1]+m[2], m[3], m[4]
	}
	phrase = strings.TrimSuffix(phrase, " at")
	if m := spokenIn.FindStringSubmatch(phrase); m != nil && (m[2] == "minute" || m[2] == "hour") {
		unit := map[string]time.Duration{"minute": time.Minute, "hour": time.Hour}[m[2]]
		return said.Add(time.Duration(countOf(m[1])) * unit), false
	}
	day, ok := spokenDay(phrase, said.In(c.capture))
	if !ok {
		return time.Time{}, false
	}
	if hour == "" {
		return remindDay(day, c.person, c.now), true
	}
	at, err := time.Parse("15:04", hour)
	if err != nil {
		return time.Time{}, false
	}
	wall := day.Add(time.Duration(at.Hour())*time.Hour + time.Duration(at.Minute())*time.Minute)
	if offset == "" {
		return wallTime(wall, c.capture), false
	}
	shift, ok := offsetOf(offset)
	if !ok {
		return time.Time{}, false
	}
	return wall.Add(-shift), false
}

func offsetOf(s string) (time.Duration, bool) {
	if s == "z" {
		return 0, true
	}
	digits := strings.ReplaceAll(s[1:], ":", "")
	hours, minutes := countOf(digits[:2]), countOf(digits[2:])
	shift := time.Duration(hours)*time.Hour + time.Duration(minutes)*time.Minute
	if s[0] == '-' {
		shift = -shift
	}
	return shift, hours < 24 && minutes < 60
}

// spokenDay applies one rule per phrase. Until 04:00 it is still the evening before.
func spokenDay(phrase string, local time.Time) (time.Time, bool) {
	today := calendarDay(local)
	wall := time.Date(local.Year(), local.Month(), local.Day(), local.Hour(), local.Minute(), local.Second(), local.Nanosecond(), time.UTC)
	speaker := calendarDay(wall.Add(-4 * time.Hour))
	monday := speaker.AddDate(0, 0, -mondayIndex(speaker.Weekday()))
	switch phrase {
	case "today", "tonight":
		return today, true
	case "tomorrow":
		return speaker.AddDate(0, 0, 1), true
	case "next week":
		return monday.AddDate(0, 0, 7), true
	case "end of week":
		friday := monday.AddDate(0, 0, 4)
		if friday.Before(speaker) {
			friday = friday.AddDate(0, 0, 7)
		}
		return friday, true
	case "end of month":
		return time.Date(today.Year(), today.Month()+1, 0, 0, 0, 0, 0, time.UTC), true
	case "next month":
		return time.Date(today.Year(), today.Month()+1, 1, 0, 0, 0, 0, time.UTC), true
	}
	if m := spokenWeek.FindStringSubmatch(phrase); m != nil {
		days := []string{"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
		weekday := slices.Index(days, m[2])
		if m[1] != "" {
			return monday.AddDate(0, 0, 7+weekday), true
		}
		return speaker.AddDate(0, 0, (weekday-mondayIndex(speaker.Weekday())+6)%7+1), true
	}
	if m := spokenIn.FindStringSubmatch(phrase); m != nil {
		return addCount(speaker, countOf(m[1]), m[2]), true
	}
	day, err := time.Parse(time.DateOnly, phrase)
	return day, err == nil && day.Year() >= 1
}

func addCount(day time.Time, count int, unit string) time.Time {
	switch unit {
	case "week":
		return day.AddDate(0, 0, 7*count)
	case "month":
		first := time.Date(day.Year(), day.Month()+time.Month(count), 1, 0, 0, 0, 0, time.UTC)
		last := first.AddDate(0, 1, -1).Day()
		return first.AddDate(0, 0, min(day.Day(), last)-1)
	}
	return day.AddDate(0, 0, count)
}

func mondayIndex(d time.Weekday) int { return (int(d) + 6) % 7 }

func calendarDay(t time.Time) time.Time {
	return time.Date(t.Year(), t.Month(), t.Day(), 0, 0, 0, 0, time.UTC)
}

// remindDay is 09:00 on a day that carried no hour, or 18:00 once 09:00 has passed.
func remindDay(day time.Time, zone *time.Location, now time.Time) time.Time {
	if morning := wallTime(day.Add(9*time.Hour), zone); morning.After(now) {
		return morning
	}
	return wallTime(day.Add(18*time.Hour), zone)
}

// as is a type assertion that reads a missing or odd value as the zero value.
func as[T any](v any) T {
	if t, ok := v.(T); ok {
		return t
	}
	var zero T
	return zero
}

func countOf(digits string) int {
	n, err := strconv.Atoi(digits)
	if err != nil {
		return 0
	}
	return n
}

func firstRunes(s string, limit int) string {
	if r := []rune(s); len(r) > limit {
		return string(r[:limit])
	}
	return s
}

func emptyDue() map[string]any {
	return map[string]any{"kind": "none", "date": nil, "instant": nil, "timezone": nil, "expression": nil, "year_basis": nil, "reason": nil}
}
