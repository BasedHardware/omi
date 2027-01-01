package gateway

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// A committed stream cannot fall back. Finish its paid attempt exactly once,
// together with any pre-output failures already present in the trace.
type chatStream struct {
	unit           *unit
	inv            rules.Invocation
	owner          string
	trace          *trace
	events         EventStream
	attempt        rules.Attempt
	cacheRequested bool
}

func (s *chatStream) write(ctx context.Context, call apix.Call, w apix.StreamWriter) error {
	defer s.events.Close()
	err := s.pipe(ctx, w)
	var status rules.UsageStatus
	s.attempt.Outcome, s.attempt.ErrorClass = rules.OutcomeSuccess, "none"
	reason := apix.ReasonOK
	if err != nil {
		status = rules.UsageIndeterminate
		reason = ReasonProviderFailed
		s.attempt.Outcome, s.attempt.ErrorClass = rules.OutcomeError, "provider_error_midstream"
		if ctx.Err() != nil || call.Err() != nil {
			s.attempt.Outcome, s.attempt.ErrorClass = rules.OutcomeCancelled, "client_cancelled"
		}
	}
	s.trace.add(s.attempt, status)
	// A disconnect ends generation, but the provider attempt has already happened.
	ledgerCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	s.unit.record(ledgerCtx, apix.AccountingCall(ledgerCtx, call), s.owner, s.unit.entries(s.inv, s.trace))
	s.unit.ports.Observer.Outcome(RouteChat, reason)
	return err
}

func (s *chatStream) pipe(ctx context.Context, w apix.StreamWriter) error {
	for ctx.Err() == nil {
		data, err := s.events.Next()
		if err != nil {
			return err
		}
		if _, err = w.Write([]byte("data: " + s.project(data) + "\n\n")); err != nil {
			return err
		}
		if err = w.Flush(); err != nil {
			return err
		}
		if data == "[DONE]" {
			return nil
		}
	}
	return ctx.Err()
}

func (s *chatStream) project(data string) string {
	v, err := rules.ParseJSON([]byte(data))
	if err != nil {
		return data
	}
	if usage, _ := v.Get("usage"); usage.Kind == rules.KindObject {
		s.attempt.Receipt = rules.ChatReceipt(v, s.cacheRequested)
		receipt := rules.Value{Kind: rules.KindObject, Obj: []rules.Member{
			{Key: "lane", Val: rules.String(s.attempt.LaneID)},
			{Key: "mode", Val: rules.String(s.attempt.CacheMode)},
			{Key: "prefix_tokens", Val: rules.Int(s.attempt.CacheablePrefixTokens)},
		}}
		v = v.With("_gateway_cache_receipt", receipt)
	}
	encoded, err := rules.Encode(v, rules.Format{ASCII: true})
	if err != nil {
		return data
	}
	return string(encoded)
}
