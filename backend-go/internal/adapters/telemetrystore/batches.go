package telemetrystore

import (
	"context"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry"
	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// maxDocumentBytes is _MAX_DAY_BYTES: the size past which an aggregate document is refused
// before the store's own limit is reached. Python measures repr(document); this measures
// the canonical JSON, which is within a few percent of it.
const maxDocumentBytes = 900_000

// Accept is _accept and _write_plan in one fenced transaction: the reads Python makes, the
// rules' plan, then the writes. Every read comes before the first write.
func (s *Store) Accept(ctx context.Context, call apix.Call, batch rules.Batch, now time.Time) (telemetry.BatchResult, error) {
	owner := call.Tenant()
	var plan rules.BatchPlan
	err := s.fenced(ctx, call, owner, func(tx *docstore.Tx) error {
		state, err := readState(tx, owner, batch.Observations, now)
		if err != nil {
			return err
		}
		planned, refused := rules.PlanBatch(owner, batch.Observations, now, state, telemetry.Digest)
		if refused != nil {
			return refused
		}
		plan = planned
		signals, err := signalWrites(tx, owner, plan)
		if err != nil {
			return err
		}
		return writePlan(tx, owner, plan, signals)
	})
	if err != nil {
		return telemetry.BatchResult{}, fault(err)
	}
	return telemetry.BatchResult{Conflict: plan.Conflict, Accepted: plan.AcceptedCount, Duplicate: plan.DuplicateCount}, nil
}

// readState reads what one batch is decided against. The rate window is read and checked
// first, so a limited owner costs two reads (the fence's marker and this one).
func readState(tx *docstore.Tx, owner string, observations []rules.Observation, now time.Time) (rules.BatchState, error) {
	state := rules.BatchState{
		Dedup: map[string]rules.Dedup{}, Attempts: map[string]*rules.Attempt{},
		Days: map[string]*rules.Day{}, Shards: map[string]*rules.Shard{},
	}
	rate, _, err := get(tx, rateCollection, rules.DocID(telemetry.Digest, owner))
	if err != nil {
		return state, err
	}
	if rate != nil {
		state.Rate = rules.RateFromDoc(rate)
	}
	if _, limited := rules.NextRate(owner, now, state.Rate); limited != nil {
		return state, limited
	}
	days, shards := map[string]bool{}, map[string]bool{}
	for _, o := range observations {
		days[o.Day] = true
		shards[rules.ObservationShardID(owner, o, telemetry.Digest)] = true
		if err := readEvent(tx, owner, o, &state); err != nil {
			return state, err
		}
	}
	for _, attempt := range state.Attempts {
		if attempt.AcceptedDay == "" {
			continue
		}
		days[attempt.AcceptedDay] = true
		if attempt.AcceptedSeriesKey != "" {
			shards[rules.DayShardID(attempt.AcceptedDay, owner, attempt.AcceptedSeriesKey, "", telemetry.Digest)] = true
		}
	}
	return state, readAggregates(tx, days, shards, now, &state)
}

// readEvent reads one observation's dedup claim and, for an upload, its attempt.
func readEvent(tx *docstore.Tx, owner string, o rules.Observation, state *rules.BatchState) error {
	if _, seen := state.Dedup[o.EventID]; !seen {
		claim, _, err := get(tx, dedupCollection, rules.DocID(telemetry.Digest, owner, o.EventID))
		if err != nil {
			return err
		}
		if claim != nil {
			state.Dedup[o.EventID] = rules.DedupFromDoc(claim)
		}
	}
	attemptID, isUpload := o.Attributes["attempt_id"].(string)
	if o.Family != "upload" || !isUpload {
		return nil
	}
	if _, seen := state.Attempts[attemptID]; seen {
		return nil
	}
	attempt, _, err := get(tx, attemptCollection, rules.DocID(telemetry.Digest, owner, attemptID))
	if err != nil || attempt == nil {
		return err
	}
	state.Attempts[attemptID] = rules.AttemptFromDoc(attempt)
	return nil
}

func sortedKeys(set map[string]bool) []string {
	out := make([]string, 0, len(set))
	for key := range set {
		out = append(out, key)
	}
	sort.Strings(out)
	return out
}

// readAggregates reads the day and shard documents a batch touches. A day outside the
// 90-day aggregate retention refuses the batch; a shard of such a day is not read.
func readAggregates(tx *docstore.Tx, days, shards map[string]bool, now time.Time, state *rules.BatchState) error {
	for _, day := range sortedKeys(days) {
		if !rules.AggregateVisible(day, now) {
			return &rules.ContractError{Status: 422, Code: "telemetry_invalid", Message: "occurred_at is outside aggregate retention"}
		}
		doc, _, err := get(tx, dayCollection, day)
		if err != nil {
			return err
		}
		if doc != nil {
			state.Days[day] = rules.DayFromDoc(doc)
		}
	}
	for _, id := range sortedKeys(shards) {
		day, _, _ := strings.Cut(id, "#")
		if !rules.AggregateVisible(day, now) {
			continue
		}
		doc, _, err := get(tx, shardCollection, id)
		if err != nil {
			return err
		}
		if doc != nil {
			state.Shards[id] = rules.ShardFromDoc(doc)
		}
	}
	return nil
}

type write struct {
	ref docstore.Ref
	doc map[string]any
}

func asInt(value any) int64 {
	switch v := value.(type) {
	case int64:
		return v
	case float64:
		return int64(v)
	}
	return 0
}

// signalWrites is plan_hour_writes: for each UTC hour in which the batch reported a device
// signal or a fallback, the owner's membership row is read, and a signal the owner had not
// yet reported in that hour adds one to the hour's count in the owner's shard of the day.
func signalWrites(tx *docstore.Tx, owner string, plan rules.BatchPlan) ([]write, error) {
	ownerHash := rules.DocID(telemetry.Digest, owner)
	shard := strconv.Itoa(rules.SignalShard(ownerHash))
	buckets := map[string]map[string]any{}
	var writes []write
	for _, hour := range rules.SignalHours(plan.Observations) {
		existing, member, err := get(tx, membershipCollection, ownerHash+"-"+hour.HourID())
		if err != nil {
			return nil, err
		}
		var seen []string
		stored := as[[]any](existing["signals"])
		for _, item := range stored {
			if text, ok := item.(string); ok {
				seen = append(seen, text)
			}
		}
		added, membership := rules.NewSignals(seen, hour.Signals)
		if len(added) == 0 {
			continue
		}
		bucket, loaded := buckets[hour.Day()]
		if !loaded {
			doc, ref, err := get(tx, hourShardCollection, hour.Day()+"-"+shard)
			if err != nil {
				return nil, err
			}
			if doc == nil {
				doc = map[string]any{"day": hour.Day(), "expires_at": hour.BucketExpiry(), "hours": map[string]any{}}
			}
			bucket, buckets[hour.Day()] = doc, doc
			writes = append(writes, write{ref: ref, doc: doc})
		}
		countSignals(bucket, hour.HourID(), added)
		members := make([]any, len(membership))
		for index, signal := range membership {
			members[index] = signal
		}
		writes = append(writes, write{ref: member, doc: map[string]any{"signals": members, "expires_at": hour.MembershipExpiry()}})
	}
	return writes, nil
}

func countSignals(bucket map[string]any, hourID string, added []string) {
	hours, ok := bucket["hours"].(map[string]any)
	if !ok {
		hours = map[string]any{}
		bucket["hours"] = hours
	}
	counts, ok := hours[hourID].(map[string]any)
	if !ok {
		counts = map[string]any{}
		hours[hourID] = counts
	}
	for _, signal := range added {
		counts[signal] = asInt(counts[signal]) + 1
	}
}

func full(message string) *rules.ContractError {
	return &rules.ContractError{Status: 503, Code: "telemetry_unavailable", Message: message}
}

// writePlan is _write_plan. A conflict writes only the rate window.
func writePlan(tx *docstore.Tx, owner string, plan rules.BatchPlan, signals []write) error {
	writes := []write{}
	add := func(collection, id string, doc map[string]any) error {
		ref, err := docstore.Doc(collection, id)
		writes = append(writes, write{ref: ref, doc: doc})
		return err
	}
	if err := add(rateCollection, rules.DocID(telemetry.Digest, owner), rules.RateDoc(plan.Rate)); err != nil {
		return err
	}
	if !plan.Conflict {
		if err := planWrites(owner, plan, add); err != nil {
			return err
		}
		writes = append(writes, signals...)
	}
	for _, item := range writes {
		if err := tx.Set(item.ref, item.doc); err != nil {
			return err
		}
	}
	return nil
}

func planWrites(owner string, plan rules.BatchPlan, add func(collection, id string, doc map[string]any) error) error {
	for eventID, claim := range plan.Dedup {
		id := rules.DocID(telemetry.Digest, owner, eventID)
		observation := as[map[string]any](storable(rules.ObservationDoc(plan.Observations[eventID])))
		if err := add(dedupCollection, id, rules.DedupDoc(claim)); err != nil {
			return err
		}
		if err := add(observationCollection, id, observation); err != nil {
			return err
		}
	}
	for attemptID, attempt := range plan.Attempts {
		if err := add(attemptCollection, rules.DocID(telemetry.Digest, owner, attemptID), rules.AttemptDoc(attempt)); err != nil {
			return err
		}
	}
	for day, doc := range plan.Days {
		stored := rules.DayDoc(doc)
		if len(rules.CanonicalJSON(stored)) > maxDocumentBytes {
			return full("daily aggregate document is full")
		}
		if err := add(dayCollection, day, stored); err != nil {
			return err
		}
	}
	for id, shard := range plan.Shards {
		stored := rules.ShardDoc(shard)
		if len(rules.CanonicalJSON(stored)) > maxDocumentBytes {
			return full("daily shard document is full; widen DAY_SHARD_COUNT")
		}
		if err := add(shardCollection, id, stored); err != nil {
			return err
		}
	}
	return nil
}

// Days loads each day's summary and the shard documents its manifest names: one point read
// and, for a day with a manifest, one equality query on the shard collection.
func (s *Store) Days(ctx context.Context, _ apix.Call, days []string) (map[string]rules.QueryDay, error) {
	out := map[string]rules.QueryDay{}
	for _, day := range days {
		summary, err := s.daySummary(ctx, day)
		if err != nil {
			return nil, fault(err)
		}
		if summary == nil {
			continue
		}
		shards, err := s.shards(ctx, day, summary)
		if err != nil {
			return nil, fault(err)
		}
		out[day] = rules.QueryDayOf(summary, shards)
	}
	return out, nil
}

func (s *Store) daySummary(ctx context.Context, day string) (*rules.Day, error) {
	if s.docs == nil {
		return nil, errNotOpened
	}
	if _, ok := rules.ParseDay(day); !ok {
		return nil, docstore.ErrPath
	}
	doc, found, err := s.docs.TelemetryDay(ctx, day)
	if err != nil || !found {
		return nil, err
	}
	return rules.DayFromDoc(doc), nil
}

// shards reads the day's shard documents and keeps the ones the summary's manifest names.
func (s *Store) shards(ctx context.Context, day string, summary *rules.Day) (map[string]*rules.Shard, error) {
	out := map[string]*rules.Shard{}
	if len(summary.Shards) == 0 {
		return out, nil
	}
	rows, err := s.docs.TelemetryDayShards(ctx, day)
	if err != nil {
		return nil, err
	}
	for _, found := range rows {
		if id := lastSegment(found.Path); summary.Shards[id] {
			out[id] = rules.ShardFromDoc(found.Fields)
		}
	}
	return out, nil
}

// Roster reads one roster document per actor. No actors means nothing to classify: no read,
// and a seeded, empty roster, as channel_roster returns for no owners. The roster counts as
// seeded when the collection holds any document, which is what Python's anchor document
// stands for; the anchor's own id, "__anchor__", is one the document store reserves and
// cannot hold, so it is not read here (DESIGN.md, T14).
func (s *Store) Roster(ctx context.Context, _ apix.Call, actors []string) (rules.Roster, error) {
	roster := rules.Roster{Seeded: true, ChannelOf: map[string]string{}}
	if len(actors) == 0 {
		return roster, nil
	}
	enrolled, err := s.collection(ctx, docstore.GroupScan{Collection: rosterCollection, Fields: []string{"channel"}, Limit: 1})
	if err != nil {
		return rules.Roster{}, fault(err)
	}
	if len(enrolled) == 0 {
		return rules.Roster{}, nil
	}
	for _, actor := range actors {
		doc, _, err := s.global(ctx, rosterCollection, actor)
		if err != nil {
			return rules.Roster{}, fault(err)
		}
		if channel, ok := doc["channel"].(string); ok && rules.InChannels(channel) {
			roster.ChannelOf[actor] = channel
		}
	}
	return roster, nil
}

// SealDay checks freshness and records the seal in the same transaction.
func (s *Store) SealDay(ctx context.Context, _ apix.Call, day string, now time.Time) (*rules.Day, error) {
	if refusal := rules.SealCheck(day, now, nil); refusal != nil {
		return nil, refusal
	}
	ref, refErr := docstore.Doc(dayCollection, day)
	if refErr != nil {
		return nil, fault(refErr)
	}
	var sealed *rules.Day
	err := s.globalWrite(ctx, func(tx *docstore.GlobalTx) error {
		var fields map[string]any
		found, err := tx.Get(ref, &fields)
		if err != nil {
			return err
		}
		var current *rules.Day
		if len(fields) > 0 {
			current = rules.DayFromDoc(fields)
		}
		if refusal := rules.SealCheck(day, now, current); refusal != nil {
			return refusal
		}
		sealed = rules.Seal(day, now, current)
		if !found || len(fields) == 0 {
			return tx.Set(ref, rules.DayDoc(sealed))
		}
		return tx.Update(ref, map[string]any{"rollup_sealed": true, "sealed_at": sealed.SealedAt})
	})
	return sealed, fault(err)
}

// PurgeExpired rechecks a bounded set of candidates before deleting them.
func (s *Store) PurgeExpired(ctx context.Context, _ apix.Call, now time.Time) (telemetry.Purged, error) {
	dedup, err := s.purgeCollection(ctx, dedupCollection, now)
	if err != nil {
		return telemetry.Purged{}, fault(err)
	}
	observations, err := s.purgeCollection(ctx, observationCollection, now)
	return telemetry.Purged{Dedup: dedup, Observations: observations}, fault(err)
}

func (s *Store) expiryCandidates(ctx context.Context, collection string, now time.Time) ([]docstore.ScanRow, error) {
	// Maintenance can scan expiry timestamps only. The underlying records
	// contain owner data and are deliberately unavailable through ScanGlobal.
	if collection != dedupCollection && collection != observationCollection {
		return nil, docstore.ErrPath
	}
	if s.docs == nil {
		return nil, errNotOpened
	}
	// Expiry is written as a UTC string with optional microseconds. Include the whole
	// cutoff second in the index scan, then compare the exact instants in the transaction.
	upper := now.UTC().Truncate(time.Second).Add(time.Second).Format("2006-01-02T15:04:05")
	return s.docs.ScanCollection(ctx, docstore.GroupScan{
		Collection: collection, Fields: []string{"expires_at"},
		Filters: []docstore.Filter{{Field: "expires_at", Operator: "<", Value: upper}},
		Orders:  []docstore.ScanOrder{{Field: "expires_at"}}, Limit: 300,
	})
}

func (s *Store) purgeCollection(ctx context.Context, collection string, now time.Time) (int, error) {
	rows, scanErr := s.expiryCandidates(ctx, collection, now)
	if scanErr != nil || len(rows) == 0 {
		return 0, scanErr
	}
	deleted := 0
	err := s.globalWrite(ctx, func(tx *docstore.GlobalTx) error {
		deleted = 0
		var expired []docstore.Ref
		for _, row := range rows {
			ref, err := docstore.Doc(collection, lastSegment(row.Path))
			if err != nil {
				return err
			}
			var fields map[string]any
			found, err := tx.Get(ref, &fields)
			if err != nil {
				return err
			}
			if found && rules.Expired(fields["expires_at"], now) {
				expired = append(expired, ref)
			}
		}
		for _, ref := range expired {
			if err := tx.Delete(ref); err != nil {
				return err
			}
		}
		deleted = len(expired)
		return nil
	})
	if err != nil {
		return 0, err
	}
	return deleted, nil
}

// Enroll stores the operator's channel roster entry.
func (s *Store) Enroll(ctx context.Context, _ apix.Call, entry rules.Enrollment, now time.Time) error {
	ref, err := docstore.Doc(rosterCollection, entry.Owner)
	if err != nil {
		return fault(err)
	}
	return fault(s.globalWrite(ctx, func(tx *docstore.GlobalTx) error {
		return tx.Set(ref, map[string]any{"owner": entry.Owner, "channel": entry.Channel, "updated_at": now.UTC()})
	}))
}
