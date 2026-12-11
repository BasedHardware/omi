package phonecalls

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// The body bounds. A number request is one short string; Twilio's form is a few dozen
// short fields.
const (
	MaxNumberBodyBytes = 4 << 10
	MaxTwiMLBodyBytes  = 64 << 10
)

// userPolicy is the policy of the five routes a signed-in user calls. None has an entry in
// Python's route policy manifest, so each is first stated here, from the Python
// dependencies: any signed-in user (get_current_user_uid, which also accepts the admin
// impersonation form), the account-deletion gate, the default timeout.
func userPolicy(effect apix.Effect, maxBody int64, limit apix.RateLimit) apix.Policy {
	return apix.Policy{Effect: effect, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID},
		Deletion: apix.GateEnforced, RateLimit: limit, Timeout: apix.TimeoutDefault,
		MaxBodyBytes: maxBody, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainUserProfile}
}

// verifyLimit bounds how often one account may ask Twilio to place a validation call. Each
// one is a paid phone call, so the route refuses when the limiter cannot be reached.
func verifyLimit() apix.RateLimit {
	return apix.RateLimit{Name: "phone_verify", Subject: apix.SubjectUID, Max: 5, Window: time.Hour,
		Outage: apix.OutageRefuse}
}

// checkLimit bounds the verification poll, which the app sends every two seconds.
func checkLimit() apix.RateLimit {
	return apix.RateLimit{Name: "phone_verify_check", Subject: apix.SubjectUID, Max: 30, Window: time.Minute,
		Outage: apix.OutageAllow}
}

// twimlPolicy is the policy of Twilio's callback: authenticated by Twilio's signature, on
// behalf of the user Twilio names, so the account-deletion gate applies.
func twimlPolicy() apix.Policy {
	return apix.Policy{Effect: apix.EffectMutation, Auth: []apix.AuthClass{apix.AuthSignedToken}, Deletion: apix.GateEnforced,
		RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: MaxTwiMLBodyBytes,
		Surface: apix.SurfaceWebhook, DataDomain: apix.DomainUserProfile}
}

// Routes are the unit's six routes, one per Python route in backend/routers/phone_calls.py,
// with Python's method and pattern byte for byte.
func (s *Service) Routes() []apix.Route {
	read := userPolicy(apix.EffectPureRead, apix.BodyNone, apix.NoRateLimit())
	bodylessWrite := userPolicy(apix.EffectMutation, apix.BodyNone, apix.NoRateLimit())
	return []apix.Route{
		{Method: "POST", Pattern: "/v1/phone/numbers/verify", Policy: userPolicy(apix.EffectMutation, MaxNumberBodyBytes, verifyLimit()),
			Handle: apix.Typed(decodeNumber, s.Verify, encodeValidation)},
		{Method: "POST", Pattern: "/v1/phone/numbers/verify/check", Policy: userPolicy(apix.EffectMutation, MaxNumberBodyBytes, checkLimit()),
			Handle: apix.Typed(decodeNumber, s.Check, encodeChecked)},
		{Method: "GET", Pattern: "/v1/phone/numbers", Policy: read,
			Handle: apix.Typed(decodeNothing, s.list, encodeNumbers)},
		{Method: "DELETE", Pattern: "/v1/phone/numbers/{phone_number_id}", Policy: bodylessWrite,
			Handle: apix.Typed(decodeNumberID, s.remove, encodeRemoved)},
		{Method: "POST", Pattern: "/v1/phone/token", Policy: bodylessWrite,
			Handle: apix.Typed(decodeNothing, s.token, encodeToken)},
		{Method: "POST", Pattern: "/v1/phone/twiml", Policy: twimlPolicy(), Verify: s.verifyTwilio,
			Handle: apix.Typed(decodeTwiML, s.TwiML, encodeTwiML)},
	}
}

// The functions below give each handler the one-request shape apix.Typed takes.

func (s *Service) list(ctx context.Context, call apix.Call, _ struct{}) ([]Number, error) {
	return s.List(ctx, call)
}

func (s *Service) remove(ctx context.Context, call apix.Call, id string) (struct{}, error) {
	return struct{}{}, s.Remove(ctx, call, id)
}

func (s *Service) token(ctx context.Context, call apix.Call, _ struct{}) (Token, error) {
	return s.Token(ctx, call)
}
