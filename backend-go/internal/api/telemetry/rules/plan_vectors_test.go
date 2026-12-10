package rules

import (
	"sort"
	"testing"
)

// The helpers below render the planner's documents in the shape the Python backend stores,
// so a plan can be compared with what plan_batch wrote for the same input.

func pythonHistogram(h *Histogram) map[string]any {
	buckets := make([]any, len(h.Buckets))
	for index, count := range h.Buckets {
		buckets[index] = count
	}
	return map[string]any{"count": h.Count, "sum_ms": h.SumMs, "buckets": buckets, "session": h.Session}
}

func pythonSeries(all map[string]*Series) map[string]any {
	out := map[string]any{}
	for key, s := range all {
		durations := map[string]any{}
		for name, hist := range s.Durations {
			durations[name] = pythonHistogram(hist)
		}
		out[key] = map[string]any{
			"platform": s.Platform, "channel": s.Channel, "family": s.Family, "dimensions": s.Dimensions,
			"counters": s.Counters, "durations": durations,
		}
	}
	return out
}

func pythonVoice(all map[string]*VoiceRow) map[string]any {
	out := map[string]any{}
	for key, row := range all {
		out[key] = map[string]any{
			"day": row.Day, "channel": row.Channel, "actor_id": row.ActorID, "health_event": row.HealthEvent,
			"outcome": row.Outcome, "reason": row.Reason, "route": row.Route, "intent": row.Intent,
			"population": row.Population, "count": row.Count, "duration_ms": row.DurationMs,
			"latency_count": row.LatencyCount,
		}
	}
	return out
}

func nullable(text string) any {
	if text == "" {
		return nil
	}
	return text
}

func pythonDay(d *Day) map[string]any {
	out := map[string]any{
		"schema_version": int64(1), "day": d.Day, "rollup_sealed": d.RollupSealed, "sealed_at": nullable(d.SealedAt),
		"accepted_observations": d.AcceptedObservations, "accepted_batches": d.AcceptedBatches,
		"last_accepted_at": nullable(d.LastAcceptedAt), "series": pythonSeries(d.Series), "voice": pythonVoice(d.Voice),
	}
	if d.Shards != nil {
		manifest := map[string]any{}
		for id := range d.Shards {
			manifest[id] = true
		}
		out["shards"] = manifest
	}
	if d.SeriesCounts != nil {
		out["series_counts"] = d.SeriesCounts
	}
	return out
}

func pythonShard(s *Shard) map[string]any {
	return map[string]any{
		"schema_version": int64(1), "day": s.Day, "shard_id": s.ShardID, "series": pythonSeries(s.Series),
		"voice": pythonVoice(s.Voice),
	}
}

func pythonAttempt(a *Attempt) map[string]any {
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

func pythonWritten(plan BatchPlan) map[string]any {
	dedup, observations, attempts, days, shards := map[string]any{}, map[string]any{}, map[string]any{}, map[string]any{}, map[string]any{}
	if !plan.Conflict {
		for id, d := range plan.Dedup {
			dedup[id] = map[string]any{
				"owner": d.Owner, "event_id": d.EventID, "content_hash": d.ContentHash, "accepted_at": d.AcceptedAt,
				"expires_at": d.ExpiresAt,
			}
		}
		for id, o := range plan.Observations {
			observations[id] = map[string]any{
				"owner": o.Owner, "event_id": o.EventID, "accepted_at": o.AcceptedAt, "expires_at": o.ExpiresAt,
				"occurred_at": o.OccurredAt, "platform": o.Platform, "channel": o.Channel, "family": o.Family,
				"attributes": o.Attributes, "content_hash": o.ContentHash,
			}
		}
		for id, a := range plan.Attempts {
			attempts[id] = pythonAttempt(a)
		}
		for id, d := range plan.Days {
			days[id] = pythonDay(d)
		}
		for id, s := range plan.Shards {
			shards[id] = pythonShard(s)
		}
	}
	return map[string]any{
		"rate":  map[string]any{"window": plan.Rate.Window, "count": plan.Rate.Count, "owner": plan.Rate.Owner},
		"dedup": dedup, "observations": observations, "attempts": attempts, "days": days, "shards": shards,
	}
}

// memoryStore is the durable state between the steps of one vector sequence.
type memoryStore struct {
	rate     map[string]Rate
	dedup    map[string]Dedup // owner\x00event
	attempts map[string]*Attempt
	days     map[string]*Day
	shards   map[string]*Shard
}

func copySeries(all map[string]*Series) map[string]*Series {
	out := make(map[string]*Series, len(all))
	for key, s := range all {
		clone := &Series{Platform: s.Platform, Channel: s.Channel, Family: s.Family,
			Dimensions: s.Dimensions, Counters: map[string]int64{}, Durations: map[string]*Histogram{}}
		for name, value := range s.Counters {
			clone.Counters[name] = value
		}
		for name, hist := range s.Durations {
			clone.Durations[name] = &Histogram{Count: hist.Count, SumMs: hist.SumMs,
				Buckets: append([]int64(nil), hist.Buckets...), Session: hist.Session}
		}
		out[key] = clone
	}
	return out
}

func copyVoice(all map[string]*VoiceRow) map[string]*VoiceRow {
	out := make(map[string]*VoiceRow, len(all))
	for key, row := range all {
		clone := *row
		out[key] = &clone
	}
	return out
}

// state loads what _accept reads for a batch: the rate, the dedup and attempt rows of its
// events, the days and shards they touch, and the accepted day and shard of each attempt.
func (m *memoryStore) state(owner string, observations []Observation) BatchState {
	state := BatchState{Dedup: map[string]Dedup{}, Attempts: map[string]*Attempt{}, Days: map[string]*Day{}, Shards: map[string]*Shard{}}
	if rate, ok := m.rate[owner]; ok {
		state.Rate = &rate
	}
	dayIDs, shardIDs := map[string]bool{}, map[string]bool{}
	for _, o := range observations {
		if d, ok := m.dedup[owner+"\x00"+o.EventID]; ok {
			state.Dedup[o.EventID] = d
		}
		dayIDs[o.Day] = true
		shardIDs[ObservationShardID(owner, o, sha256Hex)] = true
		if o.Family != "upload" {
			continue
		}
		attemptID, _ := o.Attributes["attempt_id"].(string)
		if a, ok := m.attempts[owner+"\x00"+attemptID]; ok {
			clone := *a
			state.Attempts[attemptID] = &clone
			if a.AcceptedDay != "" {
				dayIDs[a.AcceptedDay] = true
				shardIDs[DayShardID(a.AcceptedDay, owner, a.AcceptedSeriesKey, "", sha256Hex)] = true
			}
		}
	}
	for day := range dayIDs {
		if d, ok := m.days[day]; ok {
			clone := *d
			clone.Series, clone.Voice = copySeries(d.Series), copyVoice(d.Voice)
			clone.Shards, clone.SeriesCounts = map[string]bool{}, map[string]int64{}
			for id := range d.Shards {
				clone.Shards[id] = true
			}
			for key, count := range d.SeriesCounts {
				clone.SeriesCounts[key] = count
			}
			state.Days[day] = &clone
		}
	}
	for id := range shardIDs {
		if s, ok := m.shards[id]; ok {
			state.Shards[id] = &Shard{Day: s.Day, ShardID: s.ShardID, Series: copySeries(s.Series), Voice: copyVoice(s.Voice)}
		}
	}
	return state
}

func (m *memoryStore) commit(owner string, plan BatchPlan) {
	m.rate[owner] = plan.Rate
	if plan.Conflict {
		return
	}
	for id, d := range plan.Dedup {
		m.dedup[owner+"\x00"+id] = d
	}
	for id, a := range plan.Attempts {
		m.attempts[owner+"\x00"+id] = a
	}
	for id, d := range plan.Days {
		m.days[id] = d
	}
	for id, s := range plan.Shards {
		m.shards[id] = s
	}
}

func pythonSignalHours(plan BatchPlan) map[string]any {
	out := map[string]any{}
	for _, hour := range SignalHours(plan.Observations) {
		signals := make([]any, len(hour.Signals))
		for index, signal := range hour.Signals {
			signals[index] = signal
		}
		out[hour.HourID()] = signals
	}
	return out
}

// TestPlanBatchMatchesThePythonContract replays the batch sequences of
// testdata/batch_plans.json, which gen/gen_vectors.py produced by running plan_batch over an
// in-memory store: every step must return the same counts and write the same rate, dedup,
// observation, attempt, day and shard documents, and report the same signal hours.
func TestPlanBatchMatchesThePythonContract(t *testing.T) {
	t.Parallel()
	var vectors struct {
		Sequences []struct {
			Name  string `json:"name"`
			Steps []struct {
				Owner   string       `json:"owner"`
				Now     string       `json:"now"`
				Payload any          `json:"payload"`
				Error   *vectorError `json:"error"`
				Plan    *struct {
					Status         int            `json:"status"`
					AcceptedCount  int            `json:"accepted_count"`
					DuplicateCount int            `json:"duplicate_count"`
					Written        map[string]any `json:"written"`
					SignalHours    map[string]any `json:"signal_hours"`
				} `json:"plan"`
			} `json:"steps"`
		} `json:"sequences"`
	}
	loadVectors(t, "batch_plans.json", &vectors)
	if len(vectors.Sequences) < 7 {
		t.Fatalf("only %d sequences: the corpus was truncated", len(vectors.Sequences))
	}
	for _, sequence := range vectors.Sequences {
		t.Run(sequence.Name, func(t *testing.T) {
			t.Parallel()
			store := &memoryStore{rate: map[string]Rate{}, dedup: map[string]Dedup{}, attempts: map[string]*Attempt{},
				days: map[string]*Day{}, shards: map[string]*Shard{}}
			for index, step := range sequence.Steps {
				now := mustTime(t, step.Now)
				batch, fail := ValidateBatch(step.Payload, now, sha256Hex)
				var plan BatchPlan
				if fail == nil {
					plan, fail = PlanBatch(step.Owner, batch.Observations, now, store.state(step.Owner, batch.Observations), sha256Hex)
				}
				if step.Error != nil {
					if fail == nil || fail.Status != step.Error.Status || fail.Code != step.Error.Code || fail.Message != step.Error.Message {
						t.Fatalf("step %d: got %+v, Python gives %+v", index, fail, *step.Error)
					}
					if step.Error.RetryAfter != nil && fail.RetryAfter != *step.Error.RetryAfter {
						t.Fatalf("step %d: retry after %d, Python gives %d", index, fail.RetryAfter, *step.Error.RetryAfter)
					}
					continue
				}
				if fail != nil {
					t.Fatalf("step %d: refused with %q; Python accepts", index, fail.Message)
				}
				status := 200
				if plan.Conflict {
					status = 409
				}
				if status != step.Plan.Status || plan.AcceptedCount != step.Plan.AcceptedCount || plan.DuplicateCount != step.Plan.DuplicateCount {
					t.Fatalf("step %d: status %d accepted %d duplicates %d, Python gives %d %d %d", index, status,
						plan.AcceptedCount, plan.DuplicateCount, step.Plan.Status, step.Plan.AcceptedCount, step.Plan.DuplicateCount)
				}
				compareSections(t, index, pythonWritten(plan), step.Plan.Written)
				if got, want := CanonicalJSON(pythonSignalHours(plan)), CanonicalJSON(step.Plan.SignalHours); got != want {
					t.Fatalf("step %d: signal hours\n got %s\nwant %s", index, got, want)
				}
				store.commit(step.Owner, plan)
			}
		})
	}
}

func compareSections(t *testing.T, step int, got, want map[string]any) {
	t.Helper()
	sections := make([]string, 0, len(want))
	for name := range want {
		sections = append(sections, name)
	}
	sort.Strings(sections)
	for _, name := range sections {
		if g, w := CanonicalJSON(got[name]), CanonicalJSON(want[name]); g != w {
			t.Fatalf("step %d: written %s differs\n got %s\nwant %s", step, name, g, w)
		}
	}
}
