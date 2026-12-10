package phonecalls

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// signatureHeader carries Twilio's signature of the request.
const signatureHeader = "X-Twilio-Signature"

// twimlRequest is what the TwiML handler reads of Twilio's form.
type twimlRequest struct {
	// to is the number the caller dialled, as the client SDK sent it.
	to string
	// callSID is Twilio's id of the call being placed.
	callSID string
}

// verifyTwilio authenticates the TwiML callback: the signature must be Twilio's for the
// form sent, and the tenant is the SDK identity Twilio vouches for in From. The identity
// was put there by this unit's own call token.
func (s *Service) verifyTwilio(in apix.Input, _ time.Time) (apix.Principal, *apix.Error) {
	fields := rules.Form(in.Body)
	if !s.ports.Signer.ValidSignature(fields, in.Header(signatureHeader)) {
		return apix.Principal{}, refusal(statusForbidden, ReasonSignatureInvalid, detailBadSignature)
	}
	return apix.Principal{Class: apix.AuthSignedToken, Tenant: rules.Identity(fields["From"])}, nil
}

// TwiML answers Twilio's question "what do I do with this call": dial the destination
// showing the caller's verified number, or say why not. Twilio dials nothing on a refusal.
func (s *Service) TwiML(ctx context.Context, call apix.Call, request twimlRequest) (string, error) {
	if request.to == "" {
		return rules.Say(rules.SayNoDestination), nil
	}
	if call.Tenant() == "" {
		return rules.Say(rules.SayNoCallerID), nil
	}
	number, found, err := s.ports.Numbers.Primary(ctx, call)
	switch {
	case err != nil:
		return "", refused(err)
	case !found || number == "":
		return rules.Say(rules.SayNoCallerID), nil
	}
	caller, to := rules.Clean(number), rules.Clean(request.to)
	if !rules.IsE164(to) {
		return rules.Say(rules.SayBadDestination), nil
	}
	quota, err := s.quota(ctx, call)
	switch {
	case err != nil:
		return "", refused(err)
	case !quota.HasAccess() && !s.holdsSlot(ctx, call, quota, request.callSID):
		return rules.Say(rules.SayLimitReached), nil
	case !rules.DestinationAllowed(quota, to):
		return rules.Say(rules.SayDestinationBlocked), nil
	}
	return s.dial(ctx, call, quota, caller, to, request.callSID)
}

// holdsSlot reports whether this call already holds one of the month's slots: Twilio asking
// again about a call that took the last slot is answered as it was the first time. A
// counter that cannot be read holds nothing.
func (s *Service) holdsSlot(ctx context.Context, call apix.Call, quota rules.Quota, callSID string) bool {
	if !rules.NeedsReservation(quota) || callSID == "" {
		return false
	}
	held, err := s.ports.Usage.Holds(ctx, call, callSID)
	return err == nil && held
}

// dial is the last two checks before the dial instruction: the caller id must still be
// verified at Twilio, and a free plan must hold a slot for this call.
func (s *Service) dial(ctx context.Context, call apix.Call, quota rules.Quota, caller, to, callSID string) (string, error) {
	_, verified, err := s.ports.Provider.CallerID(ctx, call, caller)
	switch {
	case err != nil:
		return "", refused(err)
	case !verified:
		return rules.Say(rules.SayCallerUnverified), nil
	}
	if rules.NeedsReservation(quota) {
		reserved, err := s.ports.Usage.Reserve(ctx, call, callSID, *quota.MonthlyLimit, s.ports.Clock.Now())
		if err != nil {
			if live := call.Err(); live != nil {
				return "", live
			}
			reserved = true
		}
		if !reserved {
			return rules.Say(rules.SayLimitReached), nil
		}
	}
	return rules.Dial(caller, to, rules.TimeLimit(quota)), nil
}
