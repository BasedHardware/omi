package telemetry

import (
	"context"
	"errors"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// contractRefusal counts a contract refusal on the ingest counter and returns its response.
func (u *unit) contractRefusal(fail *rules.ContractError) *apix.Error {
	result, _ := classify(fail)
	u.ports.Metrics.Ingest(result)
	return telemetryError(fail)
}

// telemetryFault maps what a client-telemetry port returned: a contract refusal keeps its
// own response, a store fault is the contract's 503, and anything else (an owner being
// deleted among them) is the shell's to answer.
func (u *unit) telemetryFault(err error) error {
	if fail, ok := errors.AsType[*rules.ContractError](err); ok {
		return u.contractRefusal(fail)
	}
	if errors.Is(err, ErrUnavailable) {
		return u.contractRefusal(&rules.ContractError{
			Status: 503, Code: "telemetry_unavailable", Message: "durable store is unavailable",
		})
	}
	return err
}

type batchRequest struct {
	batch rules.Batch
	now   time.Time
}

// decodeBatch applies the 128 KiB bound with the contract's own body, then validate_batch.
func (u *unit) decodeBatch(in apix.Input) (batchRequest, *apix.Error) {
	if len(in.Body) > rules.MaxRequestBytes {
		return batchRequest{}, u.contractRefusal(&rules.ContractError{
			Status: 413, Code: "telemetry_too_large", Message: "request exceeds 128 KiB",
		})
	}
	payload, _, ok := decodeJSON(in.Body)
	if !ok {
		return batchRequest{}, u.contractRefusal(invalidTelemetry("request body is not valid JSON"))
	}
	now := u.clock.Now()
	batch, fail := rules.ValidateBatch(payload, now, Digest)
	if fail != nil {
		return batchRequest{}, u.contractRefusal(fail)
	}
	return batchRequest{batch: batch, now: now}, nil
}

func (u *unit) acceptBatch(ctx context.Context, call apix.Call, req batchRequest) (batchReceipt, error) {
	result, err := u.ports.Batches.Accept(ctx, call, req.batch, req.now)
	if err != nil {
		return batchReceipt{}, u.telemetryFault(err)
	}
	if result.Conflict {
		return batchReceipt{}, u.contractRefusal(&rules.ContractError{
			Status: 409, Code: "telemetry_conflict", Message: rules.ConflictMessage,
		})
	}
	u.ports.Metrics.Ingest(IngestAccepted)
	return batchReceipt{
		SchemaVersion: rules.SchemaVersion, BatchID: req.batch.ID,
		AcceptedCount: result.Accepted, DuplicateCount: result.Duplicate,
	}, nil
}

func encodeJSON[T any](body T) apix.Output { return apix.Output{Body: body} }

// decodeHomeRows is the body check of the home-rows route. Its refusals are not counted on
// the ingest counter, as in Python.
func (u *unit) decodeHomeRows(in apix.Input) (int, *apix.Error) {
	payload, _, ok := decodeJSON(in.Body)
	if !ok {
		return 0, telemetryError(invalidTelemetry("request body is not valid JSON"))
	}
	count, fail := rules.HomeRowCount(payload)
	if fail != nil {
		return 0, telemetryError(fail)
	}
	return count, nil
}

func (u *unit) homeRows(_ context.Context, call apix.Call, rowCount int) (okBody, error) {
	u.ports.Metrics.HomeRows(call.Tenant(), rowCount, u.clock.Now())
	return okBody{OK: true}, nil
}

type aggregatesRequest struct {
	days    int
	channel string
}

// decodeAggregates is the route's Query declarations (days 1 to 90, channel required)
// followed by its own channel check.
func (u *unit) decodeAggregates(in apix.Input) (aggregatesRequest, *apix.Error) {
	q := newQuery(in)
	days, ok := q.integer("days", true, 0)
	switch {
	case ok && days < 1:
		raw, _ := apix.QueryString(in, "days")
		*q.issues = append(*q.issues, apix.Issue{Type: "greater_than_equal", Loc: []any{"query", "days"}, Input: raw, Context: map[string]any{"ge": 1}, Msg: "Input should be greater than or equal to 1"})
	case ok && days > 90:
		raw, _ := apix.QueryString(in, "days")
		*q.issues = append(*q.issues, apix.Issue{Type: "less_than_equal", Loc: []any{"query", "days"}, Input: raw, Context: map[string]any{"le": 90}, Msg: "Input should be less than or equal to 90"})
	}
	channel, _ := q.text("channel", true)
	if fail := q.refusal(); fail != nil {
		return aggregatesRequest{}, fail
	}
	if !rules.InQueryChannels(channel) {
		return aggregatesRequest{}, telemetryError(invalidTelemetry("channel must be production, beta, or all"))
	}
	return aggregatesRequest{days: int(days), channel: channel}, nil
}

func (u *unit) aggregates(ctx context.Context, call apix.Call, req aggregatesRequest) (rules.Aggregates, error) {
	now := u.clock.Now()
	window, fail := rules.WindowDays(now, req.days)
	if fail != nil {
		return rules.Aggregates{}, u.contractRefusal(fail)
	}
	loaded, err := u.ports.Aggregates.Days(ctx, call, window)
	if err != nil {
		return rules.Aggregates{}, u.telemetryFault(err)
	}
	// The roster is read for exactly the actors of the rows being returned (DESIGN.md, T3).
	roster, err := u.ports.Aggregates.Roster(ctx, call, rules.VoiceActors(loaded, req.channel))
	if err != nil {
		return rules.Aggregates{}, u.telemetryFault(err)
	}
	out, fail := rules.ProjectQuery(loaded, now, req.days, req.channel, roster)
	if fail != nil {
		return rules.Aggregates{}, u.contractRefusal(fail)
	}
	if out.Stale {
		u.ports.Metrics.Ingest(IngestStale)
	}
	return out, nil
}

func encodeAggregates(out rules.Aggregates) apix.Output {
	body := rules.AggregatesDoc(out)
	delete(body, "stale")
	return apix.Output{Body: body}
}

type sealRequest struct {
	day string
	now time.Time
}

// decodeSeal reads the body as the route does (anything unreadable is an empty object) and
// applies the checks that need no stored state: the day's form and that it is settled.
func (u *unit) decodeSeal(in apix.Input) (sealRequest, *apix.Error) {
	payload, _, _ := decodeJSON(in.Body)
	day, fail := rules.SealDayRequest(payload)
	if fail != nil {
		return sealRequest{}, telemetryError(fail)
	}
	now := u.clock.Now()
	if fail := rules.SealCheck(day, now, nil); fail != nil {
		return sealRequest{}, u.contractRefusal(fail)
	}
	return sealRequest{day: day, now: now}, nil
}

func (u *unit) sealDay(ctx context.Context, call apix.Call, req sealRequest) (*rules.Day, error) {
	sealed, err := u.ports.Operations.SealDay(ctx, call, req.day, req.now)
	if err != nil {
		return nil, u.telemetryFault(err)
	}
	u.ports.Metrics.Ingest(IngestSealed)
	return sealed, nil
}

func encodeSeal(day *rules.Day) apix.Output { return apix.Output{Body: rules.DayDoc(day)} }

func decodeNothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func (u *unit) purgeExpired(ctx context.Context, call apix.Call, _ struct{}) (purgeBody, error) {
	removed, err := u.ports.Operations.PurgeExpired(ctx, call, u.clock.Now())
	if err != nil {
		return purgeBody{}, u.telemetryFault(err)
	}
	u.ports.Metrics.Ingest(IngestPurged)
	// The attempts key stays in the response: its documents carry no expiry, so the count
	// was always zero (DESIGN.md, T7).
	return purgeBody{Purged: map[string]int{
		"client_telemetry_dedup": removed.Dedup, "client_telemetry_observations": removed.Observations,
		"client_telemetry_attempts": 0,
	}}, nil
}

type enrollRequest struct {
	entry rules.Enrollment
	now   time.Time
}

func (u *unit) decodeEnroll(in apix.Input) (enrollRequest, *apix.Error) {
	payload, _, _ := decodeJSON(in.Body)
	entry, fail := rules.EnrollRequest(payload)
	switch {
	case fail != nil && fail.Message == "body must carry owner and channel":
		return enrollRequest{}, telemetryError(fail)
	case fail != nil:
		return enrollRequest{}, u.contractRefusal(fail)
	}
	return enrollRequest{entry: entry, now: u.clock.Now()}, nil
}

func (u *unit) enroll(ctx context.Context, call apix.Call, req enrollRequest) (enrollBody, error) {
	if err := u.ports.Operations.Enroll(ctx, call, req.entry, req.now); err != nil {
		return enrollBody{}, u.telemetryFault(err)
	}
	u.ports.Metrics.Ingest(IngestEnrolled)
	return enrollBody{Owner: req.entry.Owner, Channel: req.entry.Channel, UpdatedAt: rules.IsoZ(req.now)}, nil
}
