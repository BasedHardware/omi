package rules

import (
	"encoding/json"
	"strconv"
)

// The functions in this file translate the durable client-telemetry documents to and from
// the field names and shapes the Python backend stores (backend/config/client_telemetry.py,
// plan_batch and blank_day). Both runtimes read the same collections during a ramp, so the
// shape is Python's exactly, and the same shape is the seal route's receipt. A document is
// built only from map[string]any, []any, int64, string, bool and nil, which is what both
// the document store and CanonicalJSON accept.

func histogramDoc(h *Histogram) map[string]any {
	buckets := make([]any, len(h.Buckets))
	for index, count := range h.Buckets {
		buckets[index] = count
	}
	return map[string]any{"count": h.Count, "sum_ms": h.SumMs, "buckets": buckets, "session": h.Session}
}

// SeriesDoc is the stored form of a series map, keyed by series key.
func SeriesDoc(all map[string]*Series) map[string]any {
	out := make(map[string]any, len(all))
	for key, s := range all {
		dimensions, counters, durations := map[string]any{}, map[string]any{}, map[string]any{}
		for name, value := range s.Dimensions {
			dimensions[name] = value
		}
		for name, value := range s.Counters {
			counters[name] = value
		}
		for name, hist := range s.Durations {
			durations[name] = histogramDoc(hist)
		}
		out[key] = map[string]any{
			"platform": s.Platform, "channel": s.Channel, "family": s.Family, "dimensions": dimensions,
			"counters": counters, "durations": durations,
		}
	}
	return out
}

// VoiceRowDoc is the stored and served form of one voice row.
func VoiceRowDoc(row *VoiceRow) map[string]any {
	return map[string]any{
		"day": row.Day, "channel": row.Channel, "actor_id": row.ActorID, "health_event": row.HealthEvent,
		"outcome": row.Outcome, "reason": row.Reason, "route": row.Route, "intent": row.Intent,
		"population": row.Population, "count": row.Count, "duration_ms": row.DurationMs,
		"latency_count": row.LatencyCount,
	}
}

// VoiceDoc is the stored form of a voice map, keyed by voice key.
func VoiceDoc(all map[string]*VoiceRow) map[string]any {
	out := make(map[string]any, len(all))
	for key, row := range all {
		out[key] = VoiceRowDoc(row)
	}
	return out
}

func nullable(text string) any {
	if text == "" {
		return nil
	}
	return text
}

// DayDoc is the stored form of a day summary, and the seal route's receipt.
func DayDoc(d *Day) map[string]any {
	out := map[string]any{
		"schema_version": int64(SchemaVersion), "day": d.Day, "rollup_sealed": d.RollupSealed,
		"sealed_at": nullable(d.SealedAt), "accepted_observations": d.AcceptedObservations,
		"accepted_batches": d.AcceptedBatches, "last_accepted_at": nullable(d.LastAcceptedAt),
		"series": SeriesDoc(d.Series), "voice": VoiceDoc(d.Voice),
	}
	if d.Shards != nil {
		manifest := make(map[string]any, len(d.Shards))
		for id := range d.Shards {
			manifest[id] = true
		}
		out["shards"] = manifest
	}
	if d.SeriesCounts != nil {
		counts := make(map[string]any, len(d.SeriesCounts))
		for key, count := range d.SeriesCounts {
			counts[key] = count
		}
		out["series_counts"] = counts
	}
	return out
}

// ShardDoc is the stored form of a day shard.
func ShardDoc(s *Shard) map[string]any {
	return map[string]any{
		"schema_version": int64(SchemaVersion), "day": s.Day, "shard_id": s.ShardID,
		"series": SeriesDoc(s.Series), "voice": VoiceDoc(s.Voice),
	}
}

// AttemptDoc is the stored form of an upload attempt: only the fields that were set.
func AttemptDoc(a *Attempt) map[string]any {
	out := map[string]any{"owner": a.Owner, "attempt_id": a.AttemptID}
	if a.RequestTerminal != "" {
		out["request_terminal"] = a.RequestTerminal
	}
	if a.PendingSet {
		out["pending"] = a.Pending
	}
	if a.AcceptedCompleted {
		out["accepted_completed"] = true
	}
	if a.AcceptedSeriesKey != "" {
		out["accepted_series_key"] = a.AcceptedSeriesKey
	}
	if a.AcceptedDay != "" {
		out["accepted_day"] = a.AcceptedDay
	}
	return out
}

// RateDoc is the stored form of a rate window.
func RateDoc(r Rate) map[string]any {
	return map[string]any{"window": r.Window, "count": r.Count, "owner": r.Owner}
}

// DedupDoc is the stored form of a dedup claim.
func DedupDoc(d Dedup) map[string]any {
	return map[string]any{
		"owner": d.Owner, "event_id": d.EventID, "content_hash": d.ContentHash, "accepted_at": d.AcceptedAt,
		"expires_at": d.ExpiresAt,
	}
}

// ObservationDoc is the stored form of an accepted observation.
func ObservationDoc(o StoredObservation) map[string]any {
	return map[string]any{
		"owner": o.Owner, "event_id": o.EventID, "accepted_at": o.AcceptedAt, "expires_at": o.ExpiresAt,
		"occurred_at": o.OccurredAt, "platform": o.Platform, "channel": o.Channel, "family": o.Family,
		"attributes": o.Attributes, "content_hash": o.ContentHash,
	}
}

func docText(value any) string {
	text := as[string](value)
	return text
}

// docInt reads a stored integer: the store returns int64, a decoded JSON document a
// json.Number; a float with no fraction is what a hand edit can leave behind.
func docInt(value any) int64 {
	switch v := value.(type) {
	case int64:
		return v
	case int:
		return int64(v)
	case float64:
		return int64(v)
	case json.Number:
		if out, err := strconv.ParseInt(v.String(), 10, 64); err == nil {
			return out
		}
	}
	return 0
}

func seriesFromDoc(raw any) map[string]*Series {
	out := map[string]*Series{}
	all := as[map[string]any](raw)
	for key, item := range all {
		doc := as[map[string]any](item)
		s := &Series{
			Platform: docText(doc["platform"]), Channel: docText(doc["channel"]), Family: docText(doc["family"]),
			Dimensions: map[string]string{}, Counters: map[string]int64{}, Durations: map[string]*Histogram{},
		}
		dimensions := as[map[string]any](doc["dimensions"])
		for name, value := range dimensions {
			s.Dimensions[name] = docText(value)
		}
		counters := as[map[string]any](doc["counters"])
		for name, value := range counters {
			s.Counters[name] = docInt(value)
		}
		durations := as[map[string]any](doc["durations"])
		for name, value := range durations {
			s.Durations[name] = histogramFromDoc(value)
		}
		out[key] = s
	}
	return out
}

func histogramFromDoc(raw any) *Histogram {
	doc := as[map[string]any](raw)
	session := as[bool](doc["session"])
	h := &Histogram{Count: docInt(doc["count"]), SumMs: docInt(doc["sum_ms"]), Session: session}
	buckets := as[[]any](doc["buckets"])
	for _, bucket := range buckets {
		h.Buckets = append(h.Buckets, docInt(bucket))
	}
	return h
}

func voiceFromDoc(raw any) map[string]*VoiceRow {
	out := map[string]*VoiceRow{}
	all := as[map[string]any](raw)
	for key, item := range all {
		doc := as[map[string]any](item)
		out[key] = &VoiceRow{
			Day: docText(doc["day"]), Channel: docText(doc["channel"]), ActorID: docText(doc["actor_id"]),
			HealthEvent: docText(doc["health_event"]), Outcome: docText(doc["outcome"]),
			Reason: docText(doc["reason"]), Route: docText(doc["route"]), Intent: docText(doc["intent"]),
			Population: docText(doc["population"]), Count: docInt(doc["count"]),
			DurationMs: docInt(doc["duration_ms"]), LatencyCount: docInt(doc["latency_count"]),
		}
	}
	return out
}

// DayFromDoc reads a stored day summary. A document written before sharding has no shards
// manifest and carries its series and voice rows itself.
func DayFromDoc(doc map[string]any) *Day {
	sealed := as[bool](doc["rollup_sealed"])
	d := &Day{
		Day: docText(doc["day"]), RollupSealed: sealed, SealedAt: docText(doc["sealed_at"]),
		AcceptedObservations: docInt(doc["accepted_observations"]), AcceptedBatches: docInt(doc["accepted_batches"]),
		LastAcceptedAt: docText(doc["last_accepted_at"]), Series: seriesFromDoc(doc["series"]),
		Voice: voiceFromDoc(doc["voice"]),
	}
	if manifest, ok := doc["shards"].(map[string]any); ok {
		d.Shards = make(map[string]bool, len(manifest))
		for id := range manifest {
			d.Shards[id] = true
		}
	}
	if counts, ok := doc["series_counts"].(map[string]any); ok {
		d.SeriesCounts = make(map[string]int64, len(counts))
		for key, count := range counts {
			d.SeriesCounts[key] = docInt(count)
		}
	}
	return d
}

// ShardFromDoc reads a stored day shard.
func ShardFromDoc(doc map[string]any) *Shard {
	return &Shard{
		Day: docText(doc["day"]), ShardID: docText(doc["shard_id"]), Series: seriesFromDoc(doc["series"]),
		Voice: voiceFromDoc(doc["voice"]),
	}
}

// AttemptFromDoc reads a stored upload attempt.
func AttemptFromDoc(doc map[string]any) *Attempt {
	pending, pendingSet := doc["pending"].(bool)
	completed := as[bool](doc["accepted_completed"])
	return &Attempt{
		Owner: docText(doc["owner"]), AttemptID: docText(doc["attempt_id"]),
		RequestTerminal: docText(doc["request_terminal"]), PendingSet: pendingSet, Pending: pending,
		AcceptedCompleted: completed, AcceptedSeriesKey: docText(doc["accepted_series_key"]),
		AcceptedDay: docText(doc["accepted_day"]),
	}
}

// RateFromDoc reads a stored rate window.
func RateFromDoc(doc map[string]any) *Rate {
	return &Rate{Window: docInt(doc["window"]), Count: docInt(doc["count"]), Owner: docText(doc["owner"])}
}

// DedupFromDoc reads a stored dedup claim.
func DedupFromDoc(doc map[string]any) Dedup {
	expiry, isText := doc["expires_at"].(string)
	return Dedup{
		Owner: docText(doc["owner"]), EventID: docText(doc["event_id"]), ContentHash: docText(doc["content_hash"]),
		AcceptedAt: docText(doc["accepted_at"]), ExpiresAt: expiry, ExpiresAtIsText: isText,
	}
}

// AggregatesDoc is the aggregates feed as Python serves it. A bucket edge is a JSON number
// written as Python writes a float, or the string "+Inf".
func AggregatesDoc(a Aggregates) map[string]any {
	rows := make([]any, 0, len(a.Rows))
	for _, row := range a.Rows {
		durations := map[string]any{}
		for name, hist := range row.Durations {
			buckets := make([]any, 0, len(hist.Buckets))
			for _, bucket := range hist.Buckets {
				var le any = json.Number(PythonFloatRepr(bucket.LeSeconds))
				if bucket.Inf {
					le = "+Inf"
				}
				buckets = append(buckets, map[string]any{"le_seconds": le, "count": bucket.Count})
			}
			durations[name] = map[string]any{"count": hist.Count, "sum_ms": hist.SumMs, "buckets": buckets}
		}
		rows = append(rows, map[string]any{
			"day": row.Day, "platform": row.Platform, "channel": row.Channel, "family": row.Family,
			"dimensions": row.Dimensions, "counters": row.Counters, "durations": durations,
		})
	}
	voice := make([]any, 0, len(a.VoiceRows))
	for index := range a.VoiceRows {
		voice = append(voice, VoiceRowDoc(&a.VoiceRows[index]))
	}
	return map[string]any{
		"schema_version": int64(1), "generated_at": a.GeneratedAt, "coverage_start": nullable(a.CoverageStart),
		"complete_through": nullable(a.CompleteThrough), "partial": a.Partial, "available": a.Available,
		"rows": rows, "voice_rows": voice, "stale": a.Stale,
	}
}
