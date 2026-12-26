package phonecalls

import (
	"context"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/api/phonecalls/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// validationWire is VerifyPhoneNumberResponse.
type validationWire struct {
	VerificationSID string `json:"verification_sid"`
	PhoneNumber     string `json:"phone_number"`
	ValidationCode  string `json:"validation_code"`
	Status          string `json:"status"`
}

// checkedWire is CheckVerificationResponse.
type checkedWire struct {
	Verified      bool    `json:"verified"`
	PhoneNumberID *string `json:"phone_number_id"`
}

// numberWire is PhoneNumberResponse. Its fields are Number's, in Number's order.
type numberWire struct {
	ID           string  `json:"id"`
	PhoneNumber  string  `json:"phone_number"`
	FriendlyName *string `json:"friendly_name"`
	VerifiedAt   string  `json:"verified_at"`
	IsPrimary    bool    `json:"is_primary"`
}

// numbersWire is PhoneNumbersResponse.
type numbersWire struct {
	Numbers []numberWire `json:"numbers"`
}

// successWire is PhoneMutationResponse.
type successWire struct {
	Success bool `json:"success"`
}

// tokenWire is TokenResponse.
type tokenWire struct {
	AccessToken string `json:"access_token"`
	TTL         int64  `json:"ttl"`
	Identity    string `json:"identity"`
}

// quotaExceededWire is the 402 detail.
type quotaExceededWire struct {
	Error        string `json:"error"`
	MonthlyLimit *int64 `json:"monthly_limit"`
	MonthlyUsed  int64  `json:"monthly_used"`
	ResetAt      int64  `json:"reset_at"`
}

func quotaExceeded(quota rules.Quota) quotaExceededWire {
	return quotaExceededWire{Error: "phone_call_quota_exceeded", MonthlyLimit: quota.MonthlyLimit,
		MonthlyUsed: quota.Used, ResetAt: quota.ResetAt}
}

func decodeNothing(apix.Input) (struct{}, *apix.Error) { return struct{}{}, nil }

func decodeNumberID(in apix.Input) (string, *apix.Error) { return in.Path("phone_number_id"), nil }

// decodeNumber reads the body of both verification routes. A body that is not JSON is the
// shell's bad-JSON response.
func decodeNumber(in apix.Input) (string, *apix.Error) {
	number, violations := rules.NumberRequest(in.Body)
	if len(violations) == 0 {
		return number, nil
	}
	issues := make([]apix.Issue, 0, len(violations))
	for _, violation := range violations {
		if violation.Type == rules.TypeJSONInvalid {
			return "", apix.BadJSON(0)
		}
		v := apix.Issue{Type: violation.Type, Loc: violation.Loc}
		switch v.Type {
		case rules.TypeNotObject:
			v.Msg = "Input should be a valid dictionary or object to extract fields from"
			v.Input = json.RawMessage(in.Body)
		case rules.TypeMissing:
			v.Msg = "Field required"
			if len(violation.Loc) > 1 {
				v.Input = json.RawMessage(in.Body)
			}
		case rules.TypeString:
			v.Msg = "Input should be a valid string"
			var fields map[string]json.RawMessage
			if json.Unmarshal(in.Body, &fields) == nil {
				v.Input = fields["phone_number"]
			}
		}
		issues = append(issues, v)
	}
	return "", apix.Invalid(issues...)
}

func decodeTwiML(in apix.Input) (twimlRequest, *apix.Error) {
	fields := rules.Form(in.Body)
	return twimlRequest{to: fields["To"], callSID: fields["CallSid"]}, nil
}

func encodeValidation(v Validation) apix.Output {
	return apix.Output{Body: validationWire{VerificationSID: v.VerificationSID, PhoneNumber: v.PhoneNumber,
		ValidationCode: v.ValidationCode, Status: StatusPending}}
}

func encodeChecked(c Checked) apix.Output {
	wire := checkedWire{Verified: c.Verified}
	if c.Verified {
		wire.PhoneNumberID = &c.ID
	}
	return apix.Output{Body: wire}
}

func encodeNumbers(numbers []Number) apix.Output {
	wire := numbersWire{Numbers: make([]numberWire, 0, len(numbers))}
	for _, n := range numbers {
		wire.Numbers = append(wire.Numbers, numberWire(n))
	}
	return apix.Output{Body: wire}
}

func encodeRemoved(struct{}) apix.Output { return apix.Output{Body: successWire{Success: true}} }

func encodeToken(t Token) apix.Output {
	return apix.Output{Body: tokenWire{AccessToken: t.AccessToken, TTL: t.TTLSeconds, Identity: t.Identity}}
}

// twimlContentType is what Python's Response(media_type='text/xml') sends.
const twimlContentType = "text/xml; charset=utf-8"

// encodeTwiML writes the document as it is. Output.Body is JSON only, so the XML goes
// through Stream (docs/ports/phone-calls/requests/apix-signed-body-and-raw-output.md).
func encodeTwiML(document string) apix.Output {
	return apix.Output{
		Header: map[string]string{"Content-Type": twimlContentType},
		Stream: func(_ context.Context, w apix.StreamWriter) error {
			if _, err := w.Write([]byte(document)); err != nil {
				return err
			}
			return w.Flush()
		},
	}
}
