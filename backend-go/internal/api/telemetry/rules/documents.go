package rules

import (
	"maps"
	"math"
	"strconv"
	"strings"
)

// The types below are the durable client-telemetry documents as values. The adapter's
// stored structs carry the Firestore field names; these carry none.

// Histogram is one cumulative duration histogram. Buckets holds one count per edge of
// ListHistogramEdges (plus the session edge when Session is set) and a final +Inf count.
type Histogram struct {
	Count   int64
	SumMs   int64
	Buckets []int64
	Session bool
}

// Series is the counters and histograms of one (platform, channel, family, dimensions).
type Series struct {
	Platform   string
	Channel    string
	Family     string
	Dimensions map[string]string
	Counters   map[string]int64
	Durations  map[string]*Histogram
}

// VoiceRow is one per-actor voice aggregate row.
type VoiceRow struct {
	Day          string
	Channel      string
	ActorID      string
	HealthEvent  string
	Outcome      string
	Reason       string
	Route        string
	Intent       string
	Population   string
	Count        int64
	DurationMs   int64
	LatencyCount int64
}

// Shard is one of the DayShardCount per-day documents that hold series and voice rows.
type Shard struct {
	Day     string
	ShardID string
	Series  map[string]*Series
	Voice   map[string]*VoiceRow
}

// Day is the per-day summary document. Series and Voice are populated only in documents
// written before sharding (no Shards manifest); they are read, never written, here.
type Day struct {
	Day                  string
	RollupSealed         bool
	SealedAt             string // "" is null
	AcceptedObservations int64
	AcceptedBatches      int64
	LastAcceptedAt       string // "" is null
	Series               map[string]*Series
	Voice                map[string]*VoiceRow
	Shards               map[string]bool
	SeriesCounts         map[string]int64
}

// Attempt is the conservation state of one upload attempt across its phases.
type Attempt struct {
	Owner             string
	AttemptID         string
	RequestTerminal   string // "" until a terminal request phase is seen
	PendingSet        bool   // whether the document carries a pending field
	Pending           bool
	AcceptedCompleted bool
	AcceptedSeriesKey string
	AcceptedDay       string
}

// Rate is the per-owner batch rate window.
type Rate struct {
	Window int64
	Count  int64
	Owner  string
}

// Dedup is the claim on one (owner, event id).
type Dedup struct {
	Owner       string
	EventID     string
	ContentHash string
	AcceptedAt  string
	ExpiresAt   string
	// ExpiresAtIsText is false when the stored expires_at was missing or not a string,
	// which Python treats as still active.
	ExpiresAtIsText bool
}

// StoredObservation is the restricted observation document kept for 30 days.
type StoredObservation struct {
	Owner       string
	EventID     string
	AcceptedAt  string
	ExpiresAt   string
	OccurredAt  string
	Platform    string
	Channel     string
	Family      string
	Attributes  map[string]any
	ContentHash string
}

func newHistogram(session bool) *Histogram {
	width := len(ListHistogramEdges()) + 1
	if session {
		width++
	}
	return &Histogram{Buckets: make([]int64, width), Session: session}
}

// histogramEdgesMs is the finite bucket edges in milliseconds.
func histogramEdgesMs(session bool) []int64 {
	edges := ListHistogramEdges()
	if session {
		edges = append(edges, SessionEdge)
	}
	out := make([]int64, 0, len(edges))
	for _, edge := range edges {
		seconds, err := strconv.ParseFloat(edge, 64)
		if err != nil {
			continue
		}
		out = append(out, int64(math.Round(seconds*1000)))
	}
	return out
}

// add is add_histogram: a cumulative observation of one duration.
func (h *Histogram) add(durationMs int64) {
	for index, edge := range histogramEdgesMs(h.Session) {
		if index < len(h.Buckets) && durationMs <= edge {
			h.Buckets[index]++
		}
	}
	if len(h.Buckets) > 0 {
		h.Buckets[len(h.Buckets)-1]++
	}
	h.Count++
	h.SumMs += durationMs
}

func (s *Series) addCounter(name string, amount int64) {
	if len(name) < len("_total") || name[len(name)-len("_total"):] != "_total" {
		name += "_total"
	}
	s.Counters[name] += amount
}

func newSeries(o Observation) *Series {
	dims := make(map[string]string, len(o.Dimensions))
	maps.Copy(dims, o.Dimensions)
	return &Series{
		Platform: o.Platform, Channel: o.Channel, Family: o.Family, Dimensions: dims,
		Counters: map[string]int64{}, Durations: map[string]*Histogram{},
	}
}

// DayShardID is day_shard_id: the shard document one (owner, series, salt) contributes to.
func DayShardID(day, owner, seriesKey, salt string, digest Digest) string {
	sum := digest([]byte(owner + "\x00" + seriesKey + "\x00" + salt))
	if len(sum) < 8 {
		return day + "#s0"
	}
	prefix, err := strconv.ParseUint(sum[:8], 16, 32)
	if err != nil {
		return day + "#s0"
	}
	return day + "#s" + strconv.FormatUint(prefix%DayShardCount, 10)
}

// ObservationShardID is observation_shard_id. A voice turn spreads by operation id so one
// owner's many turns do not fill a single shard.
func ObservationShardID(owner string, o Observation, digest Digest) string {
	salt := ""
	if o.Family == "voice_turn" {
		if text, ok := o.Attributes["operation_id"].(string); ok {
			salt = text
		}
	}
	return DayShardID(o.Day, owner, o.SeriesKey, salt, digest)
}

// DocID is doc_id: the digest of the parts joined by NUL.
func DocID(digest Digest, parts ...string) string {
	var joined strings.Builder
	for index, part := range parts {
		if index > 0 {
			joined.WriteString("\x00")
		}
		joined.WriteString(part)
	}
	return digest([]byte(joined.String()))
}
