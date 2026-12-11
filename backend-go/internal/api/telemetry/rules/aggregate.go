package rules

import (
	"sort"
	"strconv"
	"time"
)

// WindowDays is window_days: the UTC days of a window ending today, oldest first.
func WindowDays(now time.Time, days int) ([]string, *ContractError) {
	if days < 1 || days > 90 {
		return nil, invalid("days must be between 1 and 90")
	}
	today := now.UTC().Truncate(24 * time.Hour)
	out := make([]string, 0, days)
	for offset := days - 1; offset >= 0; offset-- {
		out = append(out, DayOf(today.AddDate(0, 0, -offset)))
	}
	return out, nil
}

// ParseDay parses YYYY-MM-DD as a UTC midnight.
func ParseDay(day string) (time.Time, bool) {
	if len(day) != 10 || day[4] != '-' || day[7] != '-' {
		return time.Time{}, false
	}
	year, month, date, rest, ok := isoDate(day)
	if !ok || rest != "" {
		return time.Time{}, false
	}
	at, _, ok := dateTime(year, month, date, clockTime{}, 0)
	return at, ok
}

// AggregateVisible is aggregate_visible: a day is readable from today back to the
// 90-day aggregate retention.
func AggregateVisible(day string, now time.Time) bool {
	parsed, ok := ParseDay(day)
	if !ok {
		return false
	}
	age := now.UTC().Truncate(24 * time.Hour).Sub(parsed)
	return age >= 0 && age <= AggregateRetentionSeconds*time.Second
}

// MergeShards is merge_day_shards: the series and voice rows of a day, summed across its
// shard documents. A voice turn's shard is chosen per operation, so one voice key can sit
// in several shards and every count must add.
func MergeShards(day string, shards map[string]*Shard) (map[string]*Series, map[string]*VoiceRow) {
	ids := make([]string, 0, len(shards))
	for id := range shards {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	series, voice := map[string]*Series{}, map[string]*VoiceRow{}
	for _, id := range ids {
		shard := shards[id]
		if shard.Day != day {
			continue
		}
		for key, source := range shard.Series {
			mergeSeries(series, key, source)
		}
		for key, row := range shard.Voice {
			target, ok := voice[key]
			if !ok {
				clone := *row
				voice[key] = &clone
				continue
			}
			target.Count += row.Count
			target.DurationMs += row.DurationMs
			target.LatencyCount += row.LatencyCount
		}
	}
	return series, voice
}

func mergeSeries(into map[string]*Series, key string, source *Series) {
	target, ok := into[key]
	if !ok {
		target = &Series{
			Platform: source.Platform, Channel: source.Channel, Family: source.Family,
			Dimensions: source.Dimensions, Counters: map[string]int64{}, Durations: map[string]*Histogram{},
		}
		into[key] = target
	}
	for counter, amount := range source.Counters {
		target.Counters[counter] += amount
	}
	for name, hist := range source.Durations {
		existing, found := target.Durations[name]
		if !found {
			target.Durations[name] = &Histogram{
				Count: hist.Count, SumMs: hist.SumMs, Buckets: append([]int64(nil), hist.Buckets...), Session: hist.Session,
			}
			continue
		}
		existing.Count += hist.Count
		existing.SumMs += hist.SumMs
		for index, amount := range hist.Buckets {
			if index < len(existing.Buckets) {
				existing.Buckets[index] += amount
			}
		}
	}
}

// PublicBucket is one cumulative bucket of a served histogram. Inf marks the +Inf bucket.
type PublicBucket struct {
	LeSeconds float64
	Inf       bool
	Count     int64
}

// PublicHistogram is histogram_public: a stored histogram with its edges named.
type PublicHistogram struct {
	Count   int64
	SumMs   int64
	Buckets []PublicBucket
}

func publicHistogram(h *Histogram) PublicHistogram {
	edges := ListHistogramEdges()
	if h.Session {
		edges = append(edges, SessionEdge)
	}
	edges = append(edges, InfEdge)
	out := PublicHistogram{Count: h.Count, SumMs: h.SumMs}
	for index, edge := range edges {
		if index >= len(h.Buckets) {
			break
		}
		bucket := PublicBucket{Count: h.Buckets[index], Inf: edge == InfEdge}
		if !bucket.Inf {
			seconds, err := strconv.ParseFloat(edge, 64)
			if err != nil {
				continue
			}
			bucket.LeSeconds = seconds
		}
		out.Buckets = append(out.Buckets, bucket)
	}
	return out
}

// AggregateRow is one series of one day in the aggregates feed.
type AggregateRow struct {
	Day        string
	Platform   string
	Channel    string
	Family     string
	Dimensions map[string]string
	Counters   map[string]int64
	Durations  map[string]PublicHistogram
}

// Aggregates is the aggregates feed. CoverageStart and CompleteThrough are "" for null.
type Aggregates struct {
	GeneratedAt     string
	CoverageStart   string
	CompleteThrough string
	Partial         bool
	Available       bool
	Stale           bool
	Rows            []AggregateRow
	VoiceRows       []VoiceRow
}

// QueryDay is one day as the query sees it: the summary with its series and voice rows
// already merged from shards (or taken from a pre-sharding document).
type QueryDay struct {
	Summary *Day
	Series  map[string]*Series
	Voice   map[string]*VoiceRow
}

// QueryDayOf is load_day_merged with merge_day_for_query: a summary with a shard manifest
// takes its series and voice rows from the shard documents read for it; a pre-sharding
// summary (no manifest) carries them itself.
func QueryDayOf(summary *Day, shards map[string]*Shard) QueryDay {
	if len(summary.Shards) == 0 {
		return QueryDay{Summary: summary, Series: summary.Series, Voice: summary.Voice}
	}
	series, voice := MergeShards(summary.Day, shards)
	return QueryDay{Summary: summary, Series: series, Voice: voice}
}

// Roster classifies voice actors by channel. Seeded false means the deployment has no
// roster yet (no anchor document): voice rows are then returned unclassified and the feed
// is marked partial.
type Roster struct {
	Seeded    bool
	ChannelOf map[string]string
}

// VoiceActors lists the distinct actors of the voice rows a query would consider, which
// is exactly the set of roster documents worth reading (DESIGN.md, departure T3).
func VoiceActors(days map[string]QueryDay, channel string) []string {
	seen := map[string]bool{}
	for _, day := range days {
		for _, row := range day.Voice {
			if channel == "all" || row.Channel == channel {
				seen[row.ActorID] = true
			}
		}
	}
	return sortedKeys(seen)
}

// ProjectQuery is project_query: the aggregates feed for a window of loaded days.
func ProjectQuery(loaded map[string]QueryDay, now time.Time, days int, channel string, roster Roster) (Aggregates, *ContractError) {
	if !InQueryChannels(channel) {
		return Aggregates{}, invalid("channel must be production, beta, or all")
	}
	selected, fail := WindowDays(now, days)
	if fail != nil {
		return Aggregates{}, fail
	}
	now = now.Truncate(time.Microsecond)
	out := Aggregates{GeneratedAt: IsoZ(now), Rows: []AggregateRow{}, VoiceRows: []VoiceRow{}}
	var sealed []string
	classificationPartial := false
	for _, day := range selected {
		doc, ok := loaded[day]
		if !ok || doc.Summary == nil || !AggregateVisible(day, now) {
			continue
		}
		if doc.Summary.RollupSealed {
			sealed = append(sealed, day)
		} else if staleDay(doc.Summary, now) {
			out.Stale = true
		}
		out.Rows = append(out.Rows, seriesRows(day, doc.Series, channel)...)
		rows, partial := voiceRows(doc.Voice, channel, roster)
		out.VoiceRows = append(out.VoiceRows, rows...)
		classificationPartial = classificationPartial || partial
	}
	if len(out.Rows)+len(out.VoiceRows) > MaxQueryRows {
		return Aggregates{}, &ContractError{
			Status: 503, Code: "telemetry_query_truncated", Message: "aggregate response exceeds 50000 rows",
		}
	}
	sortRows(out.Rows)
	sortVoiceRows(out.VoiceRows)
	if len(sealed) > 0 {
		out.CoverageStart = sealed[0]
		out.CompleteThrough = completeThrough(sealed, selected[len(selected)-1])
	}
	windowSealed := len(sealed) > 0 && len(sealed) == len(selected)
	out.Available = out.CompleteThrough != ""
	out.Partial = !windowSealed || classificationPartial || out.Stale || !out.Available
	return out, nil
}

// staleDay reports an unsealed day whose last acceptance is older than the stale window.
func staleDay(day *Day, now time.Time) bool {
	if day.LastAcceptedAt == "" {
		return false
	}
	accepted, _, ok := ParseISO(day.LastAcceptedAt)
	return ok && now.Sub(accepted) > StaleAfterSeconds*time.Second
}

func seriesRows(day string, all map[string]*Series, channel string) []AggregateRow {
	var rows []AggregateRow
	for _, series := range all {
		if channel != "all" && series.Channel != channel {
			continue
		}
		durations := make(map[string]PublicHistogram, len(series.Durations))
		for name, hist := range series.Durations {
			durations[name] = publicHistogram(hist)
		}
		rows = append(rows, AggregateRow{
			Day: day, Platform: series.Platform, Channel: series.Channel, Family: series.Family,
			Dimensions: series.Dimensions, Counters: series.Counters, Durations: durations,
		})
	}
	return rows
}

// voiceRows filters a day's voice rows by channel and roster. Without a seeded roster every
// row is returned and the feed is partial; with one, an actor that is unclassified or
// classified to another channel is left out and still marks the feed partial.
func voiceRows(all map[string]*VoiceRow, channel string, roster Roster) ([]VoiceRow, bool) {
	var rows []VoiceRow
	partial := false
	for _, row := range all {
		if channel != "all" && row.Channel != channel {
			continue
		}
		if !roster.Seeded {
			partial = true
			rows = append(rows, *row)
			continue
		}
		classified, known := roster.ChannelOf[row.ActorID]
		if !known || classified != row.Channel {
			partial = true
			continue
		}
		rows = append(rows, *row)
	}
	return rows, partial
}

func sortRows(rows []AggregateRow) {
	key := func(r AggregateRow) []string {
		return []string{r.Day, r.Platform, r.Channel, r.Family, CanonicalJSON(r.Dimensions)}
	}
	sort.SliceStable(rows, func(i, j int) bool { return lessTuple(key(rows[i]), key(rows[j])) })
}

func sortVoiceRows(rows []VoiceRow) {
	key := func(r VoiceRow) []string {
		return []string{r.Day, r.Channel, r.ActorID, r.Population, r.HealthEvent, r.Route, r.Intent, r.Outcome, r.Reason}
	}
	sort.SliceStable(rows, func(i, j int) bool { return lessTuple(key(rows[i]), key(rows[j])) })
}

func lessTuple(a, b []string) bool {
	for index := range a {
		if a[index] != b[index] {
			return a[index] < b[index]
		}
	}
	return false
}

// completeThrough is the last day of the unbroken run of sealed days that starts at the
// first sealed day, never past the window's end.
func completeThrough(sealed []string, end string) string {
	set := make(map[string]bool, len(sealed))
	for _, day := range sealed {
		set[day] = true
	}
	cursor, ok := ParseDay(sealed[0])
	if !ok {
		return ""
	}
	last := ""
	for set[DayOf(cursor)] && DayOf(cursor) <= end {
		last = DayOf(cursor)
		cursor = cursor.AddDate(0, 0, 1)
	}
	return last
}
