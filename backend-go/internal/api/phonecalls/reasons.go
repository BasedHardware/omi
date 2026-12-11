package phonecalls

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The statuses the unit answers with. A unit may not import net/http.
const (
	statusBadRequest    = 400
	statusPaymentNeeded = 402
	statusForbidden     = 403
	statusNotFound      = 404
	statusConflict      = 409
	statusInternal      = 500
	statusUnavailable   = 503
)

// The reasons this unit emits besides the shell's own. A reason is the closed label of a
// response for metrics and logs; it is never on the wire.
const (
	ReasonPaidPlanRequired       apix.Reason = "paid_plan_required"
	ReasonQuotaExceeded          apix.Reason = "quota_exceeded"
	ReasonNumberInvalid          apix.Reason = "number_invalid"
	ReasonNumberAlreadyVerified  apix.Reason = "number_already_verified"
	ReasonNumberRegistered       apix.Reason = "number_registered"
	ReasonVerificationInProgress apix.Reason = "verification_in_progress"
	ReasonVerificationHeld       apix.Reason = "verification_held"
	ReasonVerificationFailed     apix.Reason = "verification_failed"
	ReasonProviderUnavailable    apix.Reason = "provider_unavailable"
	ReasonNumberNotFound         apix.Reason = "number_not_found"
	ReasonRemoveFailed           apix.Reason = "remove_failed"
	ReasonNoVerifiedNumber       apix.Reason = "no_verified_number"
	ReasonTokenFailed            apix.Reason = "token_failed"
	ReasonSignatureInvalid       apix.Reason = "signature_invalid"
	ReasonDecryptFailed          apix.Reason = "decrypt_failed"
	ReasonNumberMalformed        apix.Reason = "number_malformed"
	ReasonNumbersOverflow        apix.Reason = "numbers_overflow"
	ReasonConfigMalformed        apix.Reason = "config_malformed"
	ReasonPlansUnported          apix.Reason = "plans_unported"
)

// Reasons lists every reason the unit declares, each once.
func Reasons() []apix.Reason {
	return []apix.Reason{ReasonPaidPlanRequired, ReasonQuotaExceeded, ReasonNumberInvalid,
		ReasonNumberAlreadyVerified, ReasonNumberRegistered, ReasonVerificationInProgress,
		ReasonVerificationHeld, ReasonVerificationFailed, ReasonProviderUnavailable, ReasonNumberNotFound,
		ReasonRemoveFailed, ReasonNoVerifiedNumber, ReasonTokenFailed, ReasonSignatureInvalid,
		ReasonDecryptFailed, ReasonNumberMalformed, ReasonNumbersOverflow, ReasonConfigMalformed,
		ReasonPlansUnported}
}

// The details Python sends.
const (
	detailInternal        = "Internal Server Error"
	detailPaidOnly        = "Phone calls require a paid subscription"
	detailNotE164         = "Phone number must be in E.164 format (e.g., +15551234567)"
	detailAlreadyVerified = "Phone number already verified"
	detailRegistered      = "This phone number is already registered. If you own this number and previously verified it, check your settings."
	detailInProgress      = "A verification call is already in progress for this number. Please answer the call and enter the code."
	detailVerifyFailed    = "Failed to start phone number verification"
	detailNotFound        = "Phone number not found"
	detailRemoveFailed    = "Could not remove the phone number. Please try again."
	detailNoNumber        = "No verified phone number found. Verify a number first."
	detailTokenFailed     = "Failed to generate phone access token"
	detailBadSignature    = "Invalid Twilio signature"
)

func refusal(status int, reason apix.Reason, detail any) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
}

// refused turns a port's refusal into the response Python sends for it. Any other error is
// returned unchanged for the shell to map (an owner being deleted, a store fault).
func refused(err error) error {
	if err == nil {
		return nil
	}
	for _, known := range []struct {
		err    error
		status int
		reason apix.Reason
		detail string
	}{
		{ErrNumberNotFound, statusNotFound, ReasonNumberNotFound, detailNotFound},
		{ErrNumberUnreadable, statusInternal, ReasonDecryptFailed, detailInternal},
		{ErrNumberMalformed, statusInternal, ReasonNumberMalformed, detailInternal},
		{ErrNumbersOverflow, statusInternal, ReasonNumbersOverflow, detailInternal},
		{rules.ErrConfigMalformed, statusInternal, ReasonConfigMalformed, detailInternal},
		{ErrPlansUnported, statusInternal, ReasonPlansUnported, detailInternal},
		{ErrProviderAlreadyValidating, statusInternal, ReasonProviderUnavailable, detailInternal},
		{ErrProviderRefused, statusInternal, ReasonProviderUnavailable, detailInternal},
		{ErrProviderUnavailable, statusInternal, ReasonProviderUnavailable, detailInternal},
	} {
		if errors.Is(err, known.err) {
			return refusal(known.status, known.reason, known.detail)
		}
	}
	return err
}
