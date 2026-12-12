package rules

import "time"

// BatchState is the durable state one batch was planned against, read inside the write
// transaction. PlanBatch consumes it: the documents it returns in the plan are the ones
// passed in, changed in place, so the caller reads the state afresh on every attempt.
type BatchState struct {
	Rate     *Rate // nil when the owner has no rate document
	Dedup    map[string]Dedup
	Attempts map[string]*Attempt
	Days     map[string]*Day
	Shards   map[string]*Shard
}

// BatchPlan is what one batch writes. A conflict (Conflict true) writes only Rate.
type BatchPlan struct {
	Conflict       bool
	AcceptedCount  int
	DuplicateCount int
	Rate           Rate
	Dedup          map[string]Dedup
	Observations   map[string]StoredObservation
	// Attempts is every attempt document read or created; Python rewrites them all.
	Attempts map[string]*Attempt
	// Days and Shards hold only the documents this batch changed.
	Days   map[string]*Day
	Shards map[string]*Shard
}

// ConflictMessage is the detail of a stored-payload conflict.
const ConflictMessage = "event_id payload does not match the stored observation"

// RateWindow is the rate window an instant falls in.
func RateWindow(now time.Time) int64 {
	return now.Unix() / RateWindowSeconds
}

// NextRate is the rate-limit half of plan_batch: the rate document to write, or the 429.
// It needs only the rate document, so a limited owner costs no further reads.
func NextRate(owner string, now time.Time, current *Rate) (Rate, *ContractError) {
	window := RateWindow(now)
	count := int64(0)
	if current != nil && current.Window == window {
		count = current.Count
	}
	if count >= RateLimitBatches {
		retryAfter := RateWindowSeconds - int(now.Unix()%RateWindowSeconds)
		return Rate{}, &ContractError{
			Status: 429, Code: "telemetry_rate_limited", Message: "per-owner batch rate limit exceeded",
			RetryAfter: max(1, retryAfter),
		}
	}
	return Rate{Window: window, Count: count + 1, Owner: owner}, nil
}

// dedupActive is _dedup_active: a claim counts until its expiry; an unreadable expiry
// never expires.
func dedupActive(existing Dedup, now time.Time) bool {
	if !existing.ExpiresAtIsText {
		return true
	}
	expiry, aware, ok := ParseISO(existing.ExpiresAt)
	if !ok || !aware {
		return true
	}
	return expiry.After(now.Truncate(time.Microsecond))
}

// PlanBatch is plan_batch: it decides one atomic batch against state already read.
// Duplicate event ids move no counter; AcceptedCount + DuplicateCount is the input length.
func PlanBatch(owner string, observations []Observation, now time.Time, state BatchState, digest Digest) (BatchPlan, *ContractError) {
	rate, limited := NextRate(owner, now, state.Rate)
	if limited != nil {
		return BatchPlan{}, limited
	}
	for _, observation := range observations {
		existing, found := state.Dedup[observation.EventID]
		if found && dedupActive(existing, now) && existing.ContentHash != observation.ContentHash {
			return BatchPlan{Conflict: true, Rate: rate}, nil
		}
	}
	p := &planner{
		owner: owner, digest: digest, state: state,
		plan: BatchPlan{
			Rate: rate, Dedup: map[string]Dedup{}, Observations: map[string]StoredObservation{},
			Attempts: state.Attempts, Days: map[string]*Day{}, Shards: map[string]*Shard{},
		},
	}
	if p.plan.Attempts == nil {
		p.plan.Attempts = map[string]*Attempt{}
	}
	acceptedAt := IsoZ(now)
	dedupExpiry := IsoZ(now.Add(DedupRetentionSeconds * time.Second))
	observationExpiry := IsoZ(now.Add(ObservationRetentionSeconds * time.Second))
	seen := map[string]bool{}
	// A day's batch counter moves once per batch, from the value read.
	batchesBefore := map[string]int64{}
	for day, doc := range state.Days {
		batchesBefore[day] = doc.AcceptedBatches
	}
	for _, observation := range observations {
		existing, found := state.Dedup[observation.EventID]
		if (found && dedupActive(existing, now)) || seen[observation.EventID] {
			p.plan.DuplicateCount++
			seen[observation.EventID] = true
			continue
		}
		seen[observation.EventID] = true
		p.apply(observation)
		p.plan.AcceptedCount++
		p.plan.Dedup[observation.EventID] = Dedup{
			Owner: owner, EventID: observation.EventID, ContentHash: observation.ContentHash,
			AcceptedAt: acceptedAt, ExpiresAt: dedupExpiry, ExpiresAtIsText: true,
		}
		p.plan.Observations[observation.EventID] = StoredObservation{
			Owner: owner, EventID: observation.EventID, AcceptedAt: acceptedAt, ExpiresAt: observationExpiry,
			OccurredAt: observation.OccurredAt, Platform: observation.Platform, Channel: observation.Channel,
			Family: observation.Family, Attributes: observation.Attributes, ContentHash: observation.ContentHash,
		}
	}
	for day, doc := range p.plan.Days {
		doc.LastAcceptedAt = acceptedAt
		doc.AcceptedBatches = batchesBefore[day] + 1
	}
	return p.plan, nil
}

type planner struct {
	owner  string
	digest Digest
	state  BatchState
	plan   BatchPlan
}

func (p *planner) day(day string) *Day {
	doc, ok := p.state.Days[day]
	if !ok {
		doc = &Day{Day: day, Series: map[string]*Series{}, Voice: map[string]*VoiceRow{}}
		p.state.Days[day] = doc
	}
	p.plan.Days[day] = doc
	return doc
}

func (p *planner) shard(day, shardID string) *Shard {
	shard, ok := p.state.Shards[shardID]
	if !ok {
		shard = &Shard{Day: day, ShardID: shardID, Series: map[string]*Series{}, Voice: map[string]*VoiceRow{}}
		p.state.Shards[shardID] = shard
	}
	p.plan.Shards[shardID] = shard
	return shard
}

// apply is _apply_one: one accepted observation's contribution to the day summary, its
// shard's series and, for a voice turn, the actor's voice row.
func (p *planner) apply(o Observation) {
	doc := p.day(o.Day)
	shardID := ObservationShardID(p.owner, o, p.digest)
	shard := p.shard(o.Day, shardID)
	if doc.Shards == nil {
		doc.Shards = map[string]bool{}
	}
	doc.Shards[shardID] = true
	series, ok := shard.Series[o.SeriesKey]
	if !ok {
		series = newSeries(o)
		shard.Series[o.SeriesKey] = series
	}
	series.addCounter("observations", 1)
	if doc.SeriesCounts == nil {
		doc.SeriesCounts = map[string]int64{}
	}
	doc.SeriesCounts[o.SeriesKey]++
	switch o.Family {
	case "upload":
		p.conserveUpload(series, o)
	case "screen_task":
		for name, amount := range o.ScreenCounters {
			series.addCounter(name, amount)
		}
	default:
		if phase, ok := o.Attributes["phase"].(string); ok {
			series.addCounter(phase, 1)
		}
		if outcome, ok := o.Attributes["outcome"].(string); ok && o.Family != "voice_turn" {
			series.addCounter(outcome, 1)
		}
	}
	addDurations(series, o)
	if o.Voice != nil {
		addVoice(shard, p.owner, o)
	}
	doc.AcceptedObservations++
}

func addDurations(series *Series, o Observation) {
	for name, durationMs := range o.Durations {
		if o.Family == "screen_task" && durationMs <= 0 {
			continue
		}
		hist, ok := series.Durations[name]
		if !ok {
			hist = newHistogram(o.Family == "device_session" && name == "duration_ms")
			series.Durations[name] = hist
		}
		hist.add(durationMs)
	}
}

// VoiceKey is the identity of a voice row within a shard.
func VoiceKey(channel, actor string, v Voice) string {
	return CanonicalJSON(map[string]any{
		"channel": channel, "actor_id": actor, "health_event": v.HealthEvent, "outcome": v.Outcome,
		"reason": v.Reason, "route": v.Route, "intent": v.Intent, "population": v.Population,
	})
}

func addVoice(shard *Shard, owner string, o Observation) {
	key := VoiceKey(o.Channel, owner, *o.Voice)
	row, ok := shard.Voice[key]
	if !ok {
		row = &VoiceRow{
			Day: o.Day, Channel: o.Channel, ActorID: owner, HealthEvent: o.Voice.HealthEvent,
			Outcome: o.Voice.Outcome, Reason: o.Voice.Reason, Route: o.Voice.Route, Intent: o.Voice.Intent,
			Population: o.Voice.Population,
		}
		shard.Voice[key] = row
	}
	row.Count++
	row.DurationMs += o.Voice.DurationMs
	if o.Voice.LatencyPresent {
		row.LatencyCount++
	}
}

// conserveUpload is _upload_conservation. An attempt's request reaches at most one terminal
// (accepted, failed, deferred or completed), and an accepted attempt stays pending until its
// completion arrives, possibly in a later batch and another series.
func (p *planner) conserveUpload(series *Series, o Observation) {
	attemptID := as[string](o.Attributes["attempt_id"])
	attempt, ok := p.plan.Attempts[attemptID]
	if !ok {
		attempt = &Attempt{Owner: p.owner, AttemptID: attemptID}
		p.plan.Attempts[attemptID] = attempt
	}
	phase := as[string](o.Attributes["phase"])
	series.addCounter(phase, 1)
	switch {
	case phase == "started":
	case phase == "accepted" && attempt.RequestTerminal == "":
		attempt.RequestTerminal = "accepted"
		attempt.PendingSet, attempt.Pending = true, true
		attempt.AcceptedSeriesKey, attempt.AcceptedDay = o.SeriesKey, o.Day
		series.addCounter("pending_accepted", 1)
	case (phase == "failed" || phase == "deferred") && attempt.RequestTerminal == "":
		attempt.RequestTerminal = phase
	case phase != "completed":
	case attempt.Pending && !attempt.AcceptedCompleted:
		attempt.AcceptedCompleted = true
		attempt.PendingSet, attempt.Pending = true, false
		series.addCounter("accepted_completed", 1)
		p.settlePending(series, o, attempt)
	case attempt.RequestTerminal == "":
		attempt.RequestTerminal = "completed"
		series.addCounter("request_completed", 1)
	}
}

// settlePending takes one off the pending count of the series that accepted the attempt.
// That series may live in another shard, which is then written only if its count changed.
func (p *planner) settlePending(series *Series, o Observation, attempt *Attempt) {
	acceptedDay := attempt.AcceptedDay
	if acceptedDay == "" {
		acceptedDay = o.Day
	}
	shardID := DayShardID(acceptedDay, attempt.Owner, attempt.AcceptedSeriesKey, "", p.digest)
	target := series
	shard, loaded := p.state.Shards[shardID]
	if loaded {
		if accepted, found := shard.Series[attempt.AcceptedSeriesKey]; found {
			target = accepted
		}
	}
	if target == series && attempt.AcceptedSeriesKey != o.SeriesKey {
		return
	}
	before, had := target.Counters["pending_accepted_total"]
	after := max(0, before-1)
	target.Counters["pending_accepted_total"] = after
	if target != series && (!had || after != before) {
		p.plan.Shards[shardID] = shard
	}
}
