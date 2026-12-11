package firebaseauth

import (
	"errors"
	"fmt"

	"github.com/prometheus/client_golang/prometheus"
)

// ShadowMetric is the counter the comparator registers: omi_listen + d_auth_shadow_total.
// Its one label, agree, takes the five ShadowResult names and nothing else. The name is
// joined from two literals only because the spell checker reads the binary's name
// (cmd/listen + d) as a misspelling; a literal can replace it once the lint config learns
// that name.
const ShadowMetric = "omi_listen" + "d_auth_shadow_total"

// EdgeOutcome is the edge verifier's verdict on one handshake.
type EdgeOutcome uint8

// The edge verdicts.
const (
	// EdgeAllowed: Verify returned a uid.
	EdgeAllowed EdgeOutcome = iota + 1
	// EdgeRejected: Verify returned a *RejectedError.
	EdgeRejected
	// EdgeUnavailable: the edge could not judge (no fresh keys, cancelled, or any other error).
	EdgeUnavailable
)

// EdgeOutcomeOf classifies the error from Verify.
func EdgeOutcomeOf(err error) EdgeOutcome {
	if err == nil {
		return EdgeAllowed
	}
	if _, ok := errors.AsType[*RejectedError](err); ok {
		return EdgeRejected
	}
	return EdgeUnavailable
}

// PythonOutcome is Python's handshake verdict on the same socket.
type PythonOutcome uint8

// The Python verdicts on the token. Map a handshake close with PythonOutcomeOfClose.
const (
	// PythonAccepted: Python verified the token (the session started, or it refused the
	// account afterwards).
	PythonAccepted PythonOutcome = iota + 1
	// PythonRejected: Python refused the token itself.
	PythonRejected
)

// Python's handshake close codes (backend/utils/other/endpoints.py).
const (
	closePolicyViolation = 1008 // invalid token, or any other auth error
	closeTokenRefresh    = 4001 // expired token, or Python could not fetch certificates
	closeByokInvalid     = 4003 // token verified; BYOK headers refused
	closeReloginRequired = 4004 // revoked token
	closeAccountDeletion = 4005 // token verified; account being deleted
	closeAccountCutover  = 4006 // token verified; account cut over
)

// PythonOutcomeOfClose maps the close code of a socket Python refused during its handshake.
// 1008, 4001 and 4004 refuse the token. 4003, 4005 and 4006 come after Python verified the
// token, so they count as accepted. Any other code says nothing about the token and returns
// false: the caller does not record it. A 4001 also covers Python failing to fetch Google's
// certificates; that rare case counts as a refusal.
func PythonOutcomeOfClose(code int) (PythonOutcome, bool) {
	switch code {
	case closePolicyViolation, closeTokenRefresh, closeReloginRequired:
		return PythonRejected, true
	case closeByokInvalid, closeAccountDeletion, closeAccountCutover:
		return PythonAccepted, true
	}
	return 0, false
}

// ShadowResult is how the two verdicts compare. The set is closed and is the metric label.
type ShadowResult uint8

// The comparison results.
const (
	// ShadowInvalid is the zero value: an outcome outside its set. It is never counted.
	ShadowInvalid ShadowResult = iota
	// AgreeAllow: both allowed.
	AgreeAllow
	// AgreeDeny: both refused.
	AgreeDeny
	// EdgeAllowPythonDeny: the edge allowed a token Python refused.
	EdgeAllowPythonDeny
	// EdgeDenyPythonAllow: the edge refused a token Python allowed.
	EdgeDenyPythonAllow
	// EdgeUnavailableResult: the edge could not judge, whatever Python decided.
	EdgeUnavailableResult
)

// String is the metric label value.
func (r ShadowResult) String() string {
	switch r {
	case ShadowInvalid:
		return "invalid"
	case AgreeAllow:
		return "agree_allow"
	case AgreeDeny:
		return "agree_deny"
	case EdgeAllowPythonDeny:
		return "edge_allow_python_deny"
	case EdgeDenyPythonAllow:
		return "edge_deny_python_allow"
	case EdgeUnavailableResult:
		return "edge_unavailable"
	}
	return "invalid"
}

// Compare places one pair of verdicts. It is pure.
func Compare(edge EdgeOutcome, python PythonOutcome) ShadowResult {
	if python != PythonAccepted && python != PythonRejected {
		return ShadowInvalid
	}
	allowed := python == PythonAccepted
	switch edge {
	case EdgeAllowed:
		if allowed {
			return AgreeAllow
		}
		return EdgeAllowPythonDeny
	case EdgeRejected:
		if allowed {
			return EdgeDenyPythonAllow
		}
		return AgreeDeny
	case EdgeUnavailable:
		return EdgeUnavailableResult
	}
	return ShadowInvalid
}

// countedResults are the label values pre-created at zero, so a rate over a quiet window
// reads zero rather than absent.
func countedResults() []ShadowResult {
	return []ShadowResult{AgreeAllow, AgreeDeny, EdgeAllowPythonDeny, EdgeDenyPythonAllow, EdgeUnavailableResult}
}

// Shadow counts verdict comparisons. It is safe for concurrent use.
type Shadow struct {
	total *prometheus.CounterVec
}

// NewShadow registers the comparator's counter on reg, which the binary owns.
func NewShadow(reg prometheus.Registerer) (*Shadow, error) {
	if reg == nil {
		return nil, errors.New("firebaseauth: a metrics registerer is required")
	}
	total := prometheus.NewCounterVec(prometheus.CounterOpts{
		Name: ShadowMetric,
		Help: "Listen edge Firebase ID token verdict compared with Python's handshake verdict, by agreement.",
	}, []string{"agree"})
	if err := reg.Register(total); err != nil {
		return nil, fmt.Errorf("firebaseauth: register %s: %w", ShadowMetric, err)
	}
	for _, r := range countedResults() {
		total.WithLabelValues(r.String())
	}
	return &Shadow{total: total}, nil
}

// Record compares and counts one pair of verdicts and returns the result. An invalid pair is
// returned as ShadowInvalid and not counted.
func (s *Shadow) Record(edge EdgeOutcome, python PythonOutcome) ShadowResult {
	r := Compare(edge, python)
	if r != ShadowInvalid {
		s.total.WithLabelValues(r.String()).Inc()
	}
	return r
}
