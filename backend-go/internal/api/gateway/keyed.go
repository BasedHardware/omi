package gateway

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// keyedChat is POST /v1/chat/completions/operations: a chat completion under an idempotency
// key. The key is claimed before the provider is called and the claim covers exactly one
// dispatch; the answer, the claim's new state and the attempt's ledger record are committed
// together. A second request with the same key and body gets the stored answer and no
// provider call; one whose first outcome is unknown is refused, never dispatched again.
func (u *unit) keyedChat(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	caller, denial := u.admit(call, in)
	if refused := denied(denial); refused != nil {
		return apix.Output{}, refused
	}
	var keys []string
	if given := header(in, headerIdempotencyKey); given.Present {
		keys = []string{given.Value}
	}
	key, code := rules.AdmitKeyed(rules.KeyedAdmission{
		Enabled: u.cfg.KeyedEnabled, Keys: keys, Environment: u.cfg.KeyedEnvironment, Caller: caller,
		HeaderNames: proactivityPresent(in),
	})
	if code != rules.KeyedOK {
		return u.keyedRefuse(RouteOperations, code)
	}
	body, code := rules.KeyedBody(in.Body)
	if code != rules.KeyedOK {
		return u.keyedRefuse(RouteOperations, code)
	}
	op := operationFor(caller, u.cfg.KeyedEnvironment, key)
	cred := u.credentials(in)
	canonical, err := rules.CanonicalRequest(body, cred.Source(), cred.fingerprintKeys())
	if err != nil {
		return u.keyedRefuse(RouteOperations, rules.KeyedInvalidBody)
	}
	token := u.ports.Entropy.UUID()
	claimed, err := u.ports.Operations.Claim(ctx, call, op, token, canonical)
	if err != nil {
		return u.keyedRefuse(RouteOperations, storeCode(err))
	}
	if claimed.HasReplay {
		return u.replay(RouteOperations, key, claimed.Replay)
	}
	done := u.complete(ctx, call, in, caller, body, run{
		requestID: key, invocation: op.ID, keyed: true, scope: op.ID, environment: op.Environment,
	})
	return u.settle(ctx, call, op, token, key, done)
}

// settle commits a keyed request's outcome and renders it. A response of 500 or above is
// not a result: the claim becomes indeterminate and stays held. The attempts are recorded
// either way.
func (u *unit) settle(ctx context.Context, call apix.Call, op Operation, token, key string, done completion) (apix.Output, error) {
	raw, err := rules.Encode(done.body, rules.Format{})
	if err != nil {
		return apix.Output{}, err
	}
	var result *Stored
	if rules.Storable(done.status) {
		result = &Stored{Status: done.status, Body: raw}
	}
	entries := done.entries
	if !u.cfg.AccountingEnabled {
		entries = nil
	}
	committed, err := u.ports.Operations.Settle(ctx, call, op, token, result, entries)
	if err != nil {
		u.countLedger(DeliveryFailed, len(entries))
		return u.keyedRefuse(RouteOperations, storeCode(err))
	}
	u.countLedger(DeliveryWritten, len(entries))
	headers := map[string]string{"Cache-Control": "no-store"}
	if committed {
		headers[headerAck] = key
	}
	u.ports.Observer.Outcome(RouteOperations, done.reason)
	return apix.Output{Reason: done.reason, Status: done.status, Body: Body(raw), Header: headers}, nil
}

func (u *unit) countLedger(delivery Delivery, attempts int) {
	if attempts > 0 {
		u.ports.Observer.Ledger(delivery, attempts)
	}
}

// keyedLookup is GET /v1/chat/completions/operations/{key}: the stored completion of a key,
// without claiming or dispatching anything.
func (u *unit) keyedLookup(ctx context.Context, call apix.Call, in apix.Input) (apix.Output, error) {
	caller, denial := u.admit(call, in)
	if refused := denied(denial); refused != nil {
		return apix.Output{}, refused
	}
	key := ""
	if in.Path != nil {
		key = in.Path("key")
	}
	if code := rules.AdmitLookup(u.cfg.KeyedEnabled, key, u.cfg.KeyedEnvironment, caller); code != rules.KeyedOK {
		return u.keyedRefuse(RouteOperation, code)
	}
	stored, err := u.ports.Operations.Lookup(ctx, call, operationFor(caller, u.cfg.KeyedEnvironment, key))
	if err != nil {
		return u.keyedRefuse(RouteOperation, storeCode(err))
	}
	if code := rules.LookupCode(stored.Status); code != rules.KeyedOK {
		return u.keyedRefuse(RouteOperation, code)
	}
	return u.replay(RouteOperation, key, stored)
}

// replay returns a stored response byte for byte, acknowledged with its key.
func (u *unit) replay(route, key string, stored Stored) (apix.Output, error) {
	u.ports.Observer.Outcome(route, ReasonKeyedReplay)
	return apix.Output{
		Reason: ReasonKeyedReplay, Status: stored.Status, Body: Body(stored.Body),
		Header: map[string]string{headerAck: key, "Cache-Control": "no-store"},
	}, nil
}

// storeCode is the protocol code of a store error: the store's own refusal, or "store
// unavailable" for anything it could not classify.
func storeCode(err error) rules.ProtocolCode {
	if refusal, ok := errors.AsType[*KeyedError](err); ok {
		return refusal.Code
	}
	return rules.KeyedStoreUnavailable
}
