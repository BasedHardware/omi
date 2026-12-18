package batchstub

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchcompare"
	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const (
	retryCause queue.Cause = "replay_provider_retry"
	gateCause  queue.Cause = "replay_gate_timeout"
)

func OpenLegacy(ctx context.Context, url string) (*queue.Store, error) {
	store, err := queue.Open(ctx, url, queue.Config{
		Lease: time.Second, Backoff: 20 * time.Millisecond, GateTimeout: time.Hour,
		GateAbandoned: gateCause, MaxAttempts: 3, DeterministicMax: 2, ReconcileMax: 3, Workers: 1,
	}, []queue.Kind{batchunit.Declaration(retryCause)}, nil, clock.System{})
	if err != nil {
		return nil, err
	}
	if err := store.Migrate(ctx); err != nil {
		store.Close()
		return nil, err
	}
	return store, nil
}

type legacyPorts struct {
	replay   *Replay
	provider map[string]recognition
}

func (p *legacyPorts) Admissible(_ context.Context, a queue.Admitting, uid string) (batchunit.AccountFunding, error) {
	if err := a.Err(); err != nil {
		return batchunit.AccountFunding{}, err
	}
	return p.account(uid)
}

func (p *legacyPorts) Runnable(_ context.Context, g queue.Guarded, uid string) (batchunit.AccountFunding, error) {
	if err := g.Err(); err != nil {
		return batchunit.AccountFunding{}, err
	}
	return p.account(uid)
}

func (p *legacyPorts) account(uid string) (batchunit.AccountFunding, error) {
	f, ok := p.replay.funding[uid]
	if !ok || p.replay.erased[uid] {
		return batchunit.AccountFunding{}, errInput
	}
	return batchunit.AccountFunding{
		OwnKey: f.OwnKey, Entitlement: queue.EntitlementSnapshot{Generation: f.Generation, Exhausted: f.Exhausted},
	}, nil
}

func (p *legacyPorts) Transcribe(ctx context.Context, g queue.Guarded, req batchunit.Request) (batchunit.Transcript, error) {
	if err := g.Err(); err != nil {
		return batchunit.Transcript{}, err
	}
	if _, found := p.provider[req.Operation]; found {
		return p.Recover(ctx, g, req)
	}
	unit := p.replay.pieces[req.UnitID]
	result := p.replay.recognizer.read(unit)
	p.recordCall(req, result, false)
	if result.fault != "fail_retryable_once" {
		p.provider[req.Operation] = result
	}
	switch result.fault {
	case "fail_retryable_once", "lose_response_once":
		p.replay.stream.emit(unit.decision("retry", "retry_scheduled"), p.replay.now)
		return batchunit.Transcript{}, queue.Classify(errors.New("stubbed response failure"), queue.Retry(retryCause, 0))
	default:
		return transcript(result), nil
	}
}

func (p *legacyPorts) Recover(_ context.Context, g queue.Guarded, req batchunit.Request) (batchunit.Transcript, error) {
	if err := g.Err(); err != nil {
		return batchunit.Transcript{}, err
	}
	result, ok := p.provider[req.Operation]
	if !ok {
		return batchunit.Transcript{}, batchunit.ErrNotCommitted
	}
	p.recordCall(req, result, true)
	return transcript(result), nil
}

func (p *legacyPorts) recordCall(req batchunit.Request, result recognition, recovered bool) {
	if len(result.vad) == 0 {
		return
	}
	unit := p.replay.pieces[req.UnitID]
	service := string(req.Route)
	if req.BYOK {
		service = "byok"
	}
	event := unit.decision("recovery", "prepared")
	op, state := "stt_submit", "prepared"
	if recovered {
		event.disposition, op, state = "recovered", "stt_recover", "settled"
	}
	event.shared = map[string]any{"intent_state": state, "service": service}
	event.issued = map[string]any{"intent": req.Operation}
	event.calls = []batchcompare.External{{
		Op: op, Service: service, Identity: req.Operation, Target: req.UnitID,
		AudioS: seconds(unit.end() - unit.start()), Interval: []string{seconds(unit.start()), seconds(unit.end())},
	}}
	p.replay.stream.emit(event, p.replay.now)
}

func (*legacyPorts) Put(_ context.Context, g queue.Guarded, req batchunit.Request, _ batchunit.Transcript) (batchunit.Receipt, error) {
	if err := g.Err(); err != nil {
		return batchunit.Receipt{}, err
	}
	return batchunit.Receipt{Operation: req.Operation, Result: "sim://result/" + req.UnitID}, nil
}

func transcript(result recognition) batchunit.Transcript {
	var text strings.Builder
	for _, word := range result.words {
		text.WriteString(word.Text)
		text.WriteByte(' ')
	}
	return batchunit.Transcript{Text: text.String()}
}

func (*legacyPorts) Admitted(bool)    {}
func (*legacyPorts) Transcribed(bool) {}
