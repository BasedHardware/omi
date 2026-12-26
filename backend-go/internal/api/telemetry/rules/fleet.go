package rules

import (
	"bytes"
	"encoding/json"
	"math"
	"strings"
	"time"
)

// Fleet limits of backend/config/fleet_telemetry.py.
const (
	FleetMaxBytes    = 64 * 1024
	FleetMaxCount    = 10_000
	FleetAbsurdCount = 1_000_000
)

// FleetReason is why a fleet beacon was refused. The set is closed and is the only source
// of the rejected counter's label (REASONS in backend/config/fleet_telemetry.py).
type FleetReason string

// The fleet rejection reasons.
const (
	FleetInvalidSchema      FleetReason = "invalid_schema"
	FleetUnknownEvent       FleetReason = "unknown_event"
	FleetUnknownOutcome     FleetReason = "unknown_outcome"
	FleetUnknownHistogram   FleetReason = "unknown_histogram"
	FleetInvalidWindow      FleetReason = "invalid_window"
	FleetAbsurdCountReason  FleetReason = "absurd_count"
	FleetTooLarge           FleetReason = "too_large"
	FleetRateLimited        FleetReason = "rate_limited"
	FleetLimiterUnavailable FleetReason = "limiter_unavailable"
	FleetBodyTimeout        FleetReason = "body_timeout"
)

// FleetReasons lists every fleet rejection reason once.
func FleetReasons() []FleetReason {
	return []FleetReason{
		FleetInvalidSchema, FleetUnknownEvent, FleetUnknownOutcome, FleetUnknownHistogram, FleetInvalidWindow,
		FleetAbsurdCountReason, FleetTooLarge, FleetRateLimited, FleetLimiterUnavailable, FleetBodyTimeout,
	}
}

// FleetEdge is one histogram bucket edge: a finite upper bound or +Inf.
type FleetEdge struct {
	Le  float64
	Inf bool
}

// FleetRegistry is backend/telemetry/fleet_registry.json: the closed sets every fleet
// label comes from.
type FleetRegistry struct {
	Platforms     []string
	BuildChannels []string
	Events        map[string][]string    // event -> outcomes
	Histograms    map[string][]FleetEdge // histogram -> edges
	Backlog       FleetBacklogRegistry
}

// FleetBacklogRegistry is the registry's sync_backlog section.
type FleetBacklogRegistry struct {
	Platforms     []string
	BuildChannels []string
	Builds        []string
	Amounts       map[string][]FleetEdge
	DrainCohorts  []string
	FirmwareBands []string
	Observations  map[string][]FleetEdge
	PassOutcomes  []string
	UploadFiles   []string
}

type registryWire struct {
	Platforms     []string            `json:"platforms"`
	BuildChannels []string            `json:"build_channels"`
	Events        map[string][]string `json:"events"`
	Histograms    map[string]struct {
		Buckets []any `json:"buckets"`
	} `json:"histograms"`
	SyncBacklog struct {
		Platforms     []string         `json:"platforms"`
		BuildChannels []string         `json:"build_channels"`
		Builds        []string         `json:"builds"`
		Amounts       map[string][]any `json:"amounts"`
		Ring          struct {
			DrainCohorts  []string         `json:"drain_cohorts"`
			FirmwareBands []string         `json:"firmware_bands"`
			Observations  map[string][]any `json:"observations"`
			PassOutcomes  []string         `json:"pass_outcomes"`
		} `json:"ring"`
		UploadFiles []string `json:"upload_files"`
	} `json:"sync_backlog"`
}

// ParseFleetRegistry decodes the registry document.
func ParseFleetRegistry(raw []byte) (FleetRegistry, error) {
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var wire registryWire
	if err := decoder.Decode(&wire); err != nil || len(wire.Events) == 0 {
		return FleetRegistry{}, ErrFleetSchema
	}
	out := FleetRegistry{
		Platforms: wire.Platforms, BuildChannels: wire.BuildChannels, Events: wire.Events,
		Histograms: map[string][]FleetEdge{},
		Backlog: FleetBacklogRegistry{
			Platforms: wire.SyncBacklog.Platforms, BuildChannels: wire.SyncBacklog.BuildChannels,
			Builds: wire.SyncBacklog.Builds, Amounts: map[string][]FleetEdge{},
			DrainCohorts: wire.SyncBacklog.Ring.DrainCohorts, FirmwareBands: wire.SyncBacklog.Ring.FirmwareBands,
			Observations: map[string][]FleetEdge{}, PassOutcomes: wire.SyncBacklog.Ring.PassOutcomes,
			UploadFiles: wire.SyncBacklog.UploadFiles,
		},
	}
	for name, item := range wire.Histograms {
		out.Histograms[name] = fleetEdges(item.Buckets)
	}
	for name, edges := range wire.SyncBacklog.Amounts {
		out.Backlog.Amounts[name] = fleetEdges(edges)
	}
	for name, edges := range wire.SyncBacklog.Ring.Observations {
		out.Backlog.Observations[name] = fleetEdges(edges)
	}
	return out, nil
}

func fleetEdges(raw []any) []FleetEdge {
	out := make([]FleetEdge, 0, len(raw))
	for _, item := range raw {
		if value, ok := numeric(item); ok {
			out = append(out, FleetEdge{Le: value})
		} else {
			out = append(out, FleetEdge{Inf: true})
		}
	}
	return out
}

// FleetCounter is one accepted (event, outcome) delta, already clamped.
type FleetCounter struct {
	Event   string
	Outcome string
	Count   int64
}

// FleetHistogram is one accepted cumulative-bucket delta, already clamped.
type FleetHistogram struct {
	Name   string
	Counts []int64
}

// FleetRing is the pendant ring section of a backlog snapshot.
type FleetRing struct {
	DrainCohort  string
	FwBand       string
	Observations map[string]float64
	Passes       map[string]float64
}

// FleetBacklog is an accepted sync backlog snapshot. UploadFiles is nil when the phone did
// not report its refused recording files; an empty map is a report of none.
type FleetBacklog struct {
	Amounts     map[string]float64
	Ring        *FleetRing
	UploadFiles map[string]float64
}

// FleetSummary is a validated fleet beacon: closed labels and bounded counts only.
type FleetSummary struct {
	Platform     string
	BuildChannel string
	Counters     []FleetCounter
	Histograms   []FleetHistogram
	Backlog      *FleetBacklog
	Clamped      bool
}

// ValidateFleetSummary is validate_summary. It returns the summary to record, or the one
// reason the beacon is refused, in the order Python checks.
func ValidateFleetSummary(payload any, registry FleetRegistry, schema FleetSchema, now time.Time) (FleetSummary, FleetReason) {
	body, ok := payload.(map[string]any)
	if !ok {
		return FleetSummary{}, FleetInvalidSchema
	}
	counters, okCounters := body["counters"].([]any)
	histograms, okHistograms := body["histograms"].([]any)
	if !okCounters || !okHistograms {
		return FleetSummary{}, FleetInvalidSchema
	}
	if reason := fleetNames(counters, histograms, registry); reason != "" {
		return FleetSummary{}, reason
	}
	if !schema.Valid(payload) {
		return FleetSummary{}, FleetInvalidSchema
	}
	start, reason := fleetWindow(body, now)
	if reason != "" {
		return FleetSummary{}, reason
	}
	out := FleetSummary{Platform: fleetText(body["platform"]), BuildChannel: fleetText(body["build_channel"])}
	if snapshot, present := body["sync_backlog"].(map[string]any); present {
		if !start.Equal(start.Truncate(time.Hour)) {
			return FleetSummary{}, FleetInvalidWindow
		}
		backlog, ok := fleetBacklog(snapshot, registry.Backlog)
		if !ok {
			return FleetSummary{}, FleetInvalidSchema
		}
		out.Backlog = backlog
	}
	return fleetCounts(out, counters, histograms)
}

func fleetText(value any) string {
	text := as[string](value)
	return text
}

// fleetNames dispatches event, outcome and histogram names against the registry before the
// schema runs, so an unregistered name gets its own reason. Like Python it looks at the
// first 101 counters and 7 histograms; the schema bounds the rest.
func fleetNames(counters, histograms []any, registry FleetRegistry) FleetReason {
	for index, raw := range counters {
		if index >= 101 {
			break
		}
		item := as[map[string]any](raw)
		event, ok := item["event"].(string)
		if !ok {
			return FleetInvalidSchema
		}
		outcomes, known := registry.Events[event]
		if !known {
			return FleetUnknownEvent
		}
		if outcome, isText := item["outcome"].(string); !isText || !contains(outcomes, outcome) {
			return FleetUnknownOutcome
		}
	}
	for index, raw := range histograms {
		if index >= 7 {
			break
		}
		item := as[map[string]any](raw)
		name, ok := item["name"].(string)
		if !ok {
			return FleetInvalidSchema
		}
		if _, known := registry.Histograms[name]; !known {
			return FleetUnknownHistogram
		}
	}
	return ""
}

// fleetWindow checks the reporting window: RFC 3339 instants, positive and at most an hour
// long, started at most a day ago, ending at most five minutes ahead.
func fleetWindow(body map[string]any, now time.Time) (time.Time, FleetReason) {
	start, okStart := fleetInstant(body["window_start"])
	end, okEnd := fleetInstant(body["window_end"])
	if !okStart || !okEnd {
		return time.Time{}, FleetInvalidSchema
	}
	length := end.Sub(start)
	if length <= 0 || length > time.Hour || now.Sub(start) > 24*time.Hour || end.Sub(now) > 5*time.Minute {
		return time.Time{}, FleetInvalidWindow
	}
	return start.UTC(), ""
}

// fleetInstant accepts exactly the pattern validate_summary's regular expression accepts:
// YYYY-MM-DD, T or t, HH:MM:SS, an optional fraction, and Z, z or ±HH:MM.
func fleetInstant(value any) (time.Time, bool) {
	text, ok := value.(string)
	if !ok || len(text) < 20 || !fleetInstantShape(text) {
		return time.Time{}, false
	}
	upper := strings.ToUpper(text)
	at, aware, ok := ParseISO(upper)
	return at, ok && aware
}

// fleetDateShape is the fixed-width head of the pattern.
const fleetDateShape = "dddd-dd-ddTdd:dd:dd"

// fleetShapeByte reports whether c fits one position of fleetDateShape.
func fleetShapeByte(shape, c byte) bool {
	switch shape {
	case 'd':
		return c >= '0' && c <= '9'
	case 'T':
		return c == 'T' || c == 't'
	default:
		return c == shape
	}
}

// fleetAfterFraction drops an optional ".digits" fraction; a dot with no digit fails.
func fleetAfterFraction(rest string) (string, bool) {
	if !strings.HasPrefix(rest, ".") {
		return rest, true
	}
	end := 1
	for end < len(rest) && rest[end] >= '0' && rest[end] <= '9' {
		end++
	}
	return rest[end:], end > 1
}

func fleetInstantShape(text string) bool {
	for index := range len(fleetDateShape) {
		if !fleetShapeByte(fleetDateShape[index], text[index]) {
			return false
		}
	}
	rest, ok := fleetAfterFraction(text[len(fleetDateShape):])
	if !ok {
		return false
	}
	if rest == "Z" || rest == "z" {
		return true
	}
	if len(rest) != 6 || (rest[0] != '+' && rest[0] != '-') || rest[3] != ':' {
		return false
	}
	hours, okHours := digits(rest[1:3])
	minutes, okMinutes := digits(rest[4:6])
	return okHours && okMinutes && hours <= 23 && minutes <= 59
}

// fleetBacklog reads the snapshot's registered amounts and ring observations. The schema
// has already bounded them; this refuses a non-finite number, as Python does.
func fleetBacklog(snapshot map[string]any, registry FleetBacklogRegistry) (*FleetBacklog, bool) {
	out := &FleetBacklog{Amounts: map[string]float64{}, UploadFiles: fleetUploadFiles(snapshot)}
	for name := range registry.Amounts {
		if raw, present := snapshot[name]; present {
			value, ok := numeric(raw)
			if !ok || math.IsInf(value, 0) || math.IsNaN(value) {
				return nil, false
			}
			out.Amounts[name] = value
		}
	}
	ring, present := snapshot["ring"].(map[string]any)
	if !present {
		return out, true
	}
	out.Ring = &FleetRing{
		DrainCohort: fleetText(ring["drain_cohort"]), FwBand: fleetText(ring["fw_band"]),
		Observations: map[string]float64{}, Passes: map[string]float64{},
	}
	for name := range registry.Observations {
		if raw, has := ring[name]; has {
			value, ok := numeric(raw)
			if !ok || math.IsInf(value, 0) || math.IsNaN(value) {
				return nil, false
			}
			out.Ring.Observations[name] = value
		}
	}
	passes := as[map[string]any](ring["passes"])
	for outcome, raw := range passes {
		if value, ok := numeric(raw); ok {
			out.Ring.Passes[outcome] = value
		}
	}
	return out, true
}

// fleetUploadFiles reads the refused recording files by state; nil when the phone sent none.
func fleetUploadFiles(snapshot map[string]any) map[string]float64 {
	files, reported := snapshot["upload_files"].(map[string]any)
	if !reported {
		return nil
	}
	out := map[string]float64{}
	for state, raw := range files {
		if value, ok := numeric(raw); ok {
			out[state] = value
		}
	}
	return out
}

// fleetCounts enforces unique keys, integer and monotone counts and the absurd total, then
// clamps each count to FleetMaxCount.
func fleetCounts(out FleetSummary, counters, histograms []any) (FleetSummary, FleetReason) {
	seen := map[string]bool{}
	total := int64(0)
	for _, raw := range counters {
		item := as[map[string]any](raw)
		event, outcome := fleetText(item["event"]), fleetText(item["outcome"])
		count, isInt := fleetInt(item["count"])
		if seen[event+"\x00"+outcome] || !isInt {
			return FleetSummary{}, FleetInvalidSchema
		}
		seen[event+"\x00"+outcome] = true
		total += count
		out.Clamped = out.Clamped || count > FleetMaxCount
		out.Counters = append(out.Counters, FleetCounter{Event: event, Outcome: outcome, Count: min(count, FleetMaxCount)})
	}
	names := map[string]bool{}
	for _, raw := range histograms {
		item := as[map[string]any](raw)
		name := fleetText(item["name"])
		buckets := as[[]any](item["buckets"])
		counts, ok := fleetBucketCounts(buckets)
		if names[name] || !ok || len(counts) == 0 {
			return FleetSummary{}, FleetInvalidSchema
		}
		names[name] = true
		total += counts[len(counts)-1]
		for index, count := range counts {
			out.Clamped = out.Clamped || count > FleetMaxCount
			counts[index] = min(count, FleetMaxCount)
		}
		out.Histograms = append(out.Histograms, FleetHistogram{Name: name, Counts: counts})
	}
	if total > FleetAbsurdCount {
		return FleetSummary{}, FleetAbsurdCountReason
	}
	return out, ""
}

// fleetBucketCounts returns the bucket counts when each is an integer literal and the
// sequence never decreases (the buckets are cumulative).
func fleetBucketCounts(buckets []any) ([]int64, bool) {
	counts := make([]int64, 0, len(buckets))
	for _, raw := range buckets {
		bucket := as[map[string]any](raw)
		count, isInt := fleetInt(bucket["count"])
		if !isInt || (len(counts) > 0 && count < counts[len(counts)-1]) {
			return nil, false
		}
		counts = append(counts, count)
	}
	return counts, true
}

// fleetInt is Python's `type(value) is int`: an integer literal, not 5.0 and not a bool.
func fleetInt(value any) (int64, bool) {
	number, ok := value.(json.Number)
	if !ok || !IsIntegerLiteral(number) {
		return 0, false
	}
	parsed, err := number.Int64()
	return parsed, err == nil
}

// FleetBuildBand is extract_app_build with the registry's build allowlist: the exact build
// when it is registered, "older" for any other parsed build, "unknown" when none parses.
func FleetBuildBand(appBuildHeader, appVersionHeader string, builds []string) string {
	for _, raw := range []string{appBuildHeader, appVersionHeader} {
		if raw == "" {
			continue
		}
		if build, ok := ParseClientBuild(raw); ok {
			if contains(builds, build) {
				return build
			}
			return "older"
		}
	}
	return "unknown"
}

// FleetBucketHits is FleetHistograms.observe: for one observed value, a 1 for every edge it
// falls under (and for +Inf) and a 0 for the rest.
func FleetBucketHits(edges []FleetEdge, value float64) []int64 {
	out := make([]int64, len(edges))
	for index, edge := range edges {
		if edge.Inf || value <= edge.Le {
			out[index] = 1
		}
	}
	return out
}
