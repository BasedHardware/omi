package phonecalls

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// stepValidate names the unit's paid call for call.Operation.
const stepValidate = "validate"

// Service is the unit's handlers: each gathers nothing itself, calls one rule or port per
// step, and returns a domain value or a refusal.
type Service struct{ ports Ports }

// New returns the unit's handlers over its ports.
func New(ports Ports) *Service { return &Service{ports: ports} }

// quota resolves what the caller may do: the plan, its limits after the stored override,
// and the month's use. A counter that cannot be read counts as rules.UsageOnOutage.
func (s *Service) quota(ctx context.Context, call apix.Call) (rules.Quota, error) {
	plan, err := s.ports.Entitlements.Plan(ctx, call)
	if err != nil {
		return rules.Quota{}, err
	}
	config, err := s.ports.Overrides.Config(ctx, call)
	if err != nil {
		return rules.Quota{}, err
	}
	limits, err := rules.Effective(plan, config)
	if err != nil {
		return rules.Quota{}, err
	}
	now := s.ports.Clock.Now()
	used, err := s.ports.Usage.Count(ctx, call, now)
	if err != nil {
		if live := call.Err(); live != nil {
			return rules.Quota{}, live
		}
		used = rules.UsageOnOutage
	}
	return rules.NewQuota(plan.Profile, limits, used, now), nil
}

// admit is the access gate every user route passes first.
func (s *Service) admit(ctx context.Context, call apix.Call) error {
	quota, err := s.quota(ctx, call)
	if err != nil {
		return refused(err)
	}
	switch rules.Gate(quota) {
	case rules.AccessGranted:
		return nil
	case rules.AccessPaidOnly:
		return refusal(statusForbidden, ReasonPaidPlanRequired, detailPaidOnly)
	case rules.AccessExhausted:
		return refusal(statusPaymentNeeded, ReasonQuotaExceeded, quotaExceeded(quota))
	}
	return errors.New("phonecalls: the access gate returned no outcome")
}

// Verify starts verifying a number: the caller's intent is recorded, then Twilio is asked
// once per operation to call the number, then the answer is recorded.
func (s *Service) Verify(ctx context.Context, call apix.Call, sent string) (Validation, error) {
	if err := s.admit(ctx, call); err != nil {
		return Validation{}, err
	}
	phone := rules.Strip(sent)
	if !rules.IsE164(phone) {
		return Validation{}, refusal(statusBadRequest, ReasonNumberInvalid, detailNotE164)
	}
	operation := call.Operation(stepValidate)
	begun, err := s.ports.Claims.Begin(ctx, call, phone, operation, s.ports.Clock.Now())
	if err != nil {
		return Validation{}, refused(err)
	}
	if begun.Already {
		return Validation{}, refusal(statusConflict, ReasonNumberAlreadyVerified, detailAlreadyVerified)
	}
	switch begun.Decision {
	case rules.Start:
		return s.place(ctx, call, phone, operation)
	case rules.Replay:
		return begun.Result, nil
	case rules.Held:
		return Validation{}, refusal(statusConflict, ReasonVerificationHeld, detailInProgress)
	}
	return Validation{}, errors.New("phonecalls: the claim rule returned no decision")
}

// place makes the paid call for an intent already recorded. The intent is withdrawn only
// when Twilio definitely did not act; an unknown outcome leaves it standing, so a retry of
// the same operation never pays twice.
func (s *Service) place(ctx context.Context, call apix.Call, phone, operation string) (Validation, error) {
	result, err := s.ports.Provider.StartValidation(ctx, call, phone)
	switch {
	case err == nil:
		if recordErr := s.ports.Claims.Placed(ctx, call, phone, operation, result); recordErr != nil {
			return Validation{}, refused(recordErr)
		}
		return result, nil
	case errors.Is(err, ErrProviderAlreadyValidating):
		if withdrawErr := s.ports.Claims.Withdraw(ctx, call, phone, operation); withdrawErr != nil {
			return Validation{}, refused(withdrawErr)
		}
		_, registered, lookupErr := s.ports.Provider.CallerID(ctx, call, phone)
		switch {
		case lookupErr != nil:
			return Validation{}, refused(lookupErr)
		case registered:
			return Validation{}, refusal(statusConflict, ReasonNumberRegistered, detailRegistered)
		}
		return Validation{}, refusal(statusConflict, ReasonVerificationInProgress, detailInProgress)
	case errors.Is(err, ErrProviderRefused):
		if withdrawErr := s.ports.Claims.Withdraw(ctx, call, phone, operation); withdrawErr != nil {
			return Validation{}, refused(withdrawErr)
		}
		return Validation{}, refusal(statusInternal, ReasonVerificationFailed, detailVerifyFailed)
	case errors.Is(err, ErrProviderUnavailable):
		return Validation{}, refusal(statusInternal, ReasonProviderUnavailable, detailVerifyFailed)
	}
	return Validation{}, err
}

// Check answers a verification poll, and records the number once Twilio reports it
// verified for the user whose call Twilio accepted.
func (s *Service) Check(ctx context.Context, call apix.Call, sent string) (Checked, error) {
	if err := s.admit(ctx, call); err != nil {
		return Checked{}, err
	}
	phone, now := rules.Strip(sent), s.ports.Clock.Now()
	standing, err := s.ports.Claims.Standing(ctx, call, phone, now)
	if err != nil {
		return Checked{}, refused(err)
	}
	if standing.RecordID != "" {
		return Checked{Verified: true, ID: standing.RecordID}, nil
	}
	switch standing.Claim {
	case rules.Mine:
		return s.complete(ctx, call, phone)
	case rules.NotMine:
		return Checked{}, nil
	case rules.Expired:
		return Checked{}, refused(s.ports.Claims.Drop(ctx, call, phone, now))
	}
	return Checked{}, errors.New("phonecalls: the claim rule returned no standing")
}

// complete asks Twilio once whether the number is verified and records it. If the store
// refuses the record, the caller id Twilio now holds has no owner, so it is released.
func (s *Service) complete(ctx context.Context, call apix.Call, phone string) (Checked, error) {
	callerID, verified, err := s.ports.Provider.CallerID(ctx, call, phone)
	if errors.Is(err, ErrProviderUnavailable) {
		return Checked{}, &apix.Error{
			Status: statusInternal, Reason: ReasonProviderUnavailable, Detail: detailInternal,
			Raw: []byte(detailInternal), Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"},
		}
	}
	if err != nil {
		return Checked{}, refused(err)
	}
	if !verified {
		return Checked{}, nil
	}
	id, err := s.ports.Numbers.Save(ctx, call, phone, callerID, s.ports.Clock.Now())
	switch {
	case err == nil:
		return Checked{Verified: true, ID: id}, nil
	case errors.Is(err, ErrClaimLost):
		return Checked{}, nil
	case errors.Is(err, ErrRecordRefused) && callerID.SID != "":
		if released := s.ports.Provider.DeleteCallerID(ctx, call, callerID.SID); released != nil {
			return Checked{}, errors.Join(err, released)
		}
	}
	return Checked{}, refused(err)
}

// List returns the caller's verified numbers.
func (s *Service) List(ctx context.Context, call apix.Call) ([]Number, error) {
	if err := s.admit(ctx, call); err != nil {
		return nil, err
	}
	numbers, err := s.ports.Numbers.List(ctx, call)
	return numbers, refused(err)
}

// Remove deletes a verified number: at Twilio first, then the record, so a crash between
// the two leaves a record whose retry finds the caller id already gone.
func (s *Service) Remove(ctx context.Context, call apix.Call, id string) error {
	if err := s.admit(ctx, call); err != nil {
		return err
	}
	record, err := s.ports.Numbers.Get(ctx, call, id)
	if err != nil {
		return refused(err)
	}
	if record.ProviderSID != "" {
		if err := s.ports.Provider.DeleteCallerID(ctx, call, record.ProviderSID); err != nil {
			if live := call.Err(); live != nil {
				return live
			}
			return refusal(statusUnavailable, ReasonRemoveFailed, detailRemoveFailed)
		}
	}
	return refused(s.ports.Numbers.Delete(ctx, call, id))
}

// Token mints a call token for a caller who has a verified number.
func (s *Service) Token(ctx context.Context, call apix.Call) (Token, error) {
	if err := s.admit(ctx, call); err != nil {
		return Token{}, err
	}
	_, found, err := s.ports.Numbers.Primary(ctx, call)
	switch {
	case err != nil:
		return Token{}, refused(err)
	case !found:
		return Token{}, refusal(statusBadRequest, ReasonNoVerifiedNumber, detailNoNumber)
	}
	token, err := s.ports.Signer.AccessToken(call.Tenant(), s.ports.Clock.Now())
	if err != nil {
		return Token{}, refusal(statusInternal, ReasonTokenFailed, detailTokenFailed)
	}
	return Token{AccessToken: token, TTLSeconds: int64(rules.TokenTTL.Seconds()), Identity: call.Tenant()}, nil
}
