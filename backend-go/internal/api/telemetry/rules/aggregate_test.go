package rules

import (
	"encoding/json"
	"strconv"
	"testing"
)

func str(v any) string {
	s, _ := v.(string)
	return s
}

func num(v any) int64 {
	n, _ := v.(json.Number)
	out, _ := strconv.ParseInt(n.String(), 10, 64)
	return out
}

func seriesFromPython(raw any) map[string]*Series {
	out := map[string]*Series{}
	all, _ := raw.(map[string]any)
	for key, item := range all {
		doc, _ := item.(map[string]any)
		s := &Series{Platform: str(doc["platform"]), Channel: str(doc["channel"]), Family: str(doc["family"]),
			Dimensions: map[string]string{}, Counters: map[string]int64{}, Durations: map[string]*Histogram{}}
		dims, _ := doc["dimensions"].(map[string]any)
		for name, value := range dims {
			s.Dimensions[name] = str(value)
		}
		counters, _ := doc["counters"].(map[string]any)
		for name, value := range counters {
			s.Counters[name] = num(value)
		}
		durations, _ := doc["durations"].(map[string]any)
		for name, value := range durations {
			hist, _ := value.(map[string]any)
			session, _ := hist["session"].(bool)
			h := &Histogram{Count: num(hist["count"]), SumMs: num(hist["sum_ms"]), Session: session}
			buckets, _ := hist["buckets"].([]any)
			for _, bucket := range buckets {
				h.Buckets = append(h.Buckets, num(bucket))
			}
			s.Durations[name] = h
		}
		out[key] = s
	}
	return out
}

func voiceFromPython(raw any) map[string]*VoiceRow {
	out := map[string]*VoiceRow{}
	all, _ := raw.(map[string]any)
	for key, item := range all {
		doc, _ := item.(map[string]any)
		out[key] = &VoiceRow{
			Day: str(doc["day"]), Channel: str(doc["channel"]), ActorID: str(doc["actor_id"]),
			HealthEvent: str(doc["health_event"]), Outcome: str(doc["outcome"]), Reason: str(doc["reason"]),
			Route: str(doc["route"]), Intent: str(doc["intent"]), Population: str(doc["population"]),
			Count: num(doc["count"]), DurationMs: num(doc["duration_ms"]), LatencyCount: num(doc["latency_count"]),
		}
	}
	return out
}

func dayFromPython(doc map[string]any) *Day {
	sealed, _ := doc["rollup_sealed"].(bool)
	d := &Day{
		Day: str(doc["day"]), RollupSealed: sealed, SealedAt: str(doc["sealed_at"]),
		AcceptedObservations: num(doc["accepted_observations"]), AcceptedBatches: num(doc["accepted_batches"]),
		LastAcceptedAt: str(doc["last_accepted_at"]), Series: seriesFromPython(doc["series"]), Voice: voiceFromPython(doc["voice"]),
	}
	if manifest, ok := doc["shards"].(map[string]any); ok {
		d.Shards = map[string]bool{}
		for id := range manifest {
			d.Shards[id] = true
		}
	}
	return d
}

func pythonAggregates(a Aggregates) map[string]any {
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
		for _, rendered := range pythonVoice(map[string]*VoiceRow{"k": &a.VoiceRows[index]}) {
			voice = append(voice, rendered)
		}
	}
	return map[string]any{
		"schema_version": int64(1), "generated_at": a.GeneratedAt, "coverage_start": nullable(a.CoverageStart),
		"complete_through": nullable(a.CompleteThrough), "partial": a.Partial, "available": a.Available,
		"rows": rows, "voice_rows": voice, "stale": a.Stale,
	}
}

// TestProjectQueryMatchesThePythonContract replays testdata/aggregates.json, produced by
// merge_day_for_query and project_query: sealed runs, gaps, staleness, channel filters, a
// seeded and an unseeded roster, and a pre-sharding day document.
func TestProjectQueryMatchesThePythonContract(t *testing.T) {
	t.Parallel()
	var vectors struct {
		Now    string                    `json:"now"`
		Shards map[string]map[string]any `json:"shards"`
		Cases  []struct {
			Name    string                    `json:"name"`
			Days    int                       `json:"days"`
			Channel string                    `json:"channel"`
			Roster  map[string]string         `json:"roster"`
			DayDocs map[string]map[string]any `json:"day_docs"`
			Expect  any                       `json:"expect"`
		} `json:"cases"`
	}
	loadVectors(t, "aggregates.json", &vectors)
	now := mustTime(t, vectors.Now)
	shards := map[string]*Shard{}
	for id, doc := range vectors.Shards {
		shards[id] = &Shard{Day: str(doc["day"]), ShardID: id, Series: seriesFromPython(doc["series"]), Voice: voiceFromPython(doc["voice"])}
	}
	if len(vectors.Cases) < 11 {
		t.Fatalf("only %d cases: the corpus was truncated", len(vectors.Cases))
	}
	for _, tc := range vectors.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			t.Parallel()
			loaded := map[string]QueryDay{}
			for day, doc := range tc.DayDocs {
				summary := dayFromPython(doc)
				own := map[string]*Shard{}
				for id := range summary.Shards {
					if shard, ok := shards[id]; ok {
						own[id] = shard
					}
				}
				loaded[day] = QueryDayOf(summary, own)
			}
			roster := Roster{Seeded: tc.Roster != nil, ChannelOf: tc.Roster}
			got, fail := ProjectQuery(loaded, now, tc.Days, tc.Channel, roster)
			if fail != nil {
				t.Fatalf("refused: %s", fail.Message)
			}
			if g, w := CanonicalJSON(pythonAggregates(got)), CanonicalJSON(tc.Expect); g != w {
				t.Fatalf("feed differs\n got %s\nwant %s", g, w)
			}
		})
	}
}

func TestVoiceActorsAreTheDistinctActorsOfTheChannel(t *testing.T) {
	t.Parallel()
	days := map[string]QueryDay{"2026-12-09": {Voice: map[string]*VoiceRow{
		"a": {ActorID: "uid-test-b", Channel: "production"},
		"b": {ActorID: "uid-test-a", Channel: "beta"},
		"c": {ActorID: "uid-test-b", Channel: "production"},
	}}}
	if got := VoiceActors(days, "all"); len(got) != 2 || got[0] != "uid-test-a" || got[1] != "uid-test-b" {
		t.Fatalf("all: %v", got)
	}
	if got := VoiceActors(days, "beta"); len(got) != 1 || got[0] != "uid-test-a" {
		t.Fatalf("beta: %v", got)
	}
}

func TestProjectQueryRefusesAnUnknownChannelAndWindow(t *testing.T) {
	t.Parallel()
	now := mustTime(t, "2026-12-10T12:00:00Z")
	if _, fail := ProjectQuery(nil, now, 3, "staging", Roster{}); fail == nil || fail.Message != "channel must be production, beta, or all" {
		t.Fatalf("channel: %+v", fail)
	}
	if _, fail := ProjectQuery(nil, now, 91, "all", Roster{}); fail == nil || fail.Message != "days must be between 1 and 90" {
		t.Fatalf("days: %+v", fail)
	}
}
