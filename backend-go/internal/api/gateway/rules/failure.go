package rules

import "strings"

// FailureClass is the gateway's bounded classification of a provider attempt that did not
// succeed. It is gateway-owned: never derived from a provider's message text.
type FailureClass string

// The failure classes. The values are wire and ledger text shared with Python.
const (
	FailureNone                 FailureClass = ""
	TimeoutBeforeOutput         FailureClass = "timeout_before_output"
	Provider402OmiPaid          FailureClass = "provider_402_omi_paid"
	Provider429OmiPaid          FailureClass = "provider_429_omi_paid"
	ReservedCapacityUnavailable FailureClass = "reserved_capacity_unavailable"
	Provider5xxOmiPaid          FailureClass = "provider_5xx_omi_paid"
	ProviderInvalidRequest      FailureClass = "provider_invalid_request"
	BYOKAuth                    FailureClass = "byok_auth"
	BYOKQuota                   FailureClass = "byok_quota"
	BYOKRateLimit               FailureClass = "byok_rate_limit"
	BYOKUnsupportedProvider     FailureClass = "byok_unsupported_provider"
	MissingBYOKKey              FailureClass = "missing_byok_key"
	CapabilityMismatch          FailureClass = "capability_mismatch"
	InvalidConfig               FailureClass = "invalid_config"
)

// ErrorCode is the "code" of a gateway error body.
type ErrorCode string

// The error codes.
const (
	CodeInvalidRequest          ErrorCode = "invalid_request"
	CodeModelNotFound           ErrorCode = "model_not_found"
	CodeUnsupportedModel        ErrorCode = "unsupported_model"
	CodeCapabilityNotSupported  ErrorCode = "capability_not_supported"
	CodeInvalidRouteConfig      ErrorCode = "invalid_route_config"
	CodeProviderAuthFailure     ErrorCode = "credential_failure"
	CodeProviderRequestRejected ErrorCode = "provider_request_rejected"
	CodeProviderFailure         ErrorCode = "provider_failure"
)

// Failure is a gateway error before it is written: an OpenAI-shaped body with two bounded
// classifiers added.
type Failure struct {
	Code    ErrorCode
	Class   FailureClass
	Message string
	// Param names the request field at fault; HasParam false writes null.
	Param    string
	HasParam bool
	// Rejection is the provider's refusal, bounded; empty or "none" is not written.
	Rejection string
}

// Status is the HTTP status of a gateway error. A throttled BYOK key is a 429, not the 401
// its credential code would give: answering 401 tells the caller the key is invalid and
// makes a transient failure look permanent.
func Status(f Failure) int {
	if f.Class == BYOKRateLimit || f.Class == BYOKQuota {
		return 429
	}
	switch f.Code {
	case CodeModelNotFound:
		return 404
	case CodeInvalidRequest, CodeUnsupportedModel, CodeCapabilityNotSupported, CodeProviderRequestRejected:
		return 400
	case CodeProviderAuthFailure:
		return 401
	case CodeInvalidRouteConfig:
		return 503
	case CodeProviderFailure:
		return 502
	}
	return 500
}

// ErrorType is the OpenAI error category for a gateway error.
func ErrorType(f Failure) string {
	if f.Class == BYOKRateLimit || f.Class == BYOKQuota {
		return "rate_limit_error"
	}
	switch f.Code {
	case CodeProviderAuthFailure:
		return "authentication_error"
	case CodeInvalidRequest, CodeInvalidRouteConfig, CodeUnsupportedModel, CodeCapabilityNotSupported,
		CodeProviderRequestRejected:
		return "invalid_request_error"
	case CodeModelNotFound, CodeProviderFailure:
		return "api_error"
	}
	return "api_error"
}

// ErrorBody is the wire form of a gateway error: {"error": {...}} with message, type, param
// and code always present and the two classifiers only when set.
func ErrorBody(f Failure) Value {
	param := Null()
	if f.HasParam {
		param = String(f.Param)
	}
	inner := Value{Kind: KindObject, Obj: []Member{
		{Key: "message", Val: String(f.Message)},
		{Key: "type", Val: String(ErrorType(f))},
		{Key: "param", Val: param},
		{Key: "code", Val: String(string(f.Code))},
	}}
	if f.Class != FailureNone {
		inner.Obj = append(inner.Obj, Member{Key: "failure_class", Val: String(string(f.Class))})
	}
	if f.Rejection != "" && f.Rejection != "none" {
		inner.Obj = append(inner.Obj, Member{Key: "provider_rejection", Val: String(f.Rejection)})
	}
	return Value{Kind: KindObject, Obj: []Member{{Key: "error", Val: inner}}}
}

// InvalidRequest is a request the gateway refuses before any provider is called.
func InvalidRequest(message, param string) Failure {
	return Failure{Code: CodeInvalidRequest, Message: message, Param: param, HasParam: param != ""}
}

// ProviderFault is one failed provider attempt as the provider adapter classified it.
type ProviderFault struct {
	UsageReported bool
	Class         FailureClass
	Rejection     string
	// RetryAfterSeconds is a seconds-form Retry-After; HasRetryAfter false means absent or
	// an HTTP date.
	RetryAfterSeconds float64
	HasRetryAfter     bool
	// UpstreamStatus is the provider's HTTP status, or zero when no response arrived.
	UpstreamStatus int
}

// FromProviderFault turns a failed attempt into the error a client sees. The message names
// the class only: provider text never reaches a response.
func FromProviderFault(fault ProviderFault, byok bool) Failure {
	out := Failure{
		Class: fault.Class, Message: "provider request failed: " + string(fault.Class),
		Param: "provider", HasParam: true, Rejection: fault.Rejection,
	}
	switch {
	case fault.Class == InvalidConfig:
		out.Code = CodeInvalidRouteConfig
	case fault.Class == CapabilityMismatch:
		out.Code = CodeCapabilityNotSupported
	case fault.Class == ProviderInvalidRequest:
		out.Code = CodeProviderRequestRejected
	case byok || IsBYOKClass(fault.Class):
		out.Code = CodeProviderAuthFailure
	default:
		out.Code = CodeProviderFailure
	}
	return out
}

// IsBYOKClass reports whether a failure is about the caller's own key. Such a failure is
// always shown to the caller and never answered by spending a company key instead.
func IsBYOKClass(class FailureClass) bool {
	switch class {
	case MissingBYOKKey, BYOKAuth, BYOKQuota, BYOKRateLimit, BYOKUnsupportedProvider:
		return true
	case FailureNone, TimeoutBeforeOutput, Provider402OmiPaid, Provider429OmiPaid, ReservedCapacityUnavailable,
		Provider5xxOmiPaid, ProviderInvalidRequest, CapabilityMismatch, InvalidConfig:
		return false
	}
	return false
}

// Retryable reports whether the same provider may be tried again inside one request.
func Retryable(class FailureClass) bool {
	switch class {
	case TimeoutBeforeOutput, Provider429OmiPaid, Provider5xxOmiPaid:
		return true
	case FailureNone, Provider402OmiPaid, ReservedCapacityUnavailable, ProviderInvalidRequest, BYOKAuth, BYOKQuota,
		BYOKRateLimit, BYOKUnsupportedProvider, MissingBYOKKey, CapabilityMismatch, InvalidConfig:
		return false
	}
	return false
}

// ClassifyStatus maps a provider's HTTP error status to a failure class. body is a bounded
// preview used only to pick an allowlisted rejection label for a 4xx.
func ClassifyStatus(status int, body []byte, byok bool, retryAfter string) ProviderFault {
	fault := ProviderFault{UpstreamStatus: status}
	switch {
	case status == 401 || status == 403:
		fault.Class = pick(byok, BYOKAuth, InvalidConfig)
	case status == 408:
		fault.Class = TimeoutBeforeOutput
	case status == 402:
		fault.Class = pick(byok, BYOKQuota, Provider402OmiPaid)
	case status == 429:
		fault.Class = pick(byok, BYOKRateLimit, Provider429OmiPaid)
		fault.RetryAfterSeconds, fault.HasRetryAfter = RetryAfterSeconds(retryAfter)
	case status >= 500:
		fault.Class = Provider5xxOmiPaid
	default:
		fault.Rejection = Rejection(body)
		fault.Class = pick(strings.HasPrefix(fault.Rejection, "unsupported_"), CapabilityMismatch, ProviderInvalidRequest)
	}
	return fault
}

func pick(condition bool, yes, no FailureClass) FailureClass {
	if condition {
		return yes
	}
	return no
}

// RetryAfterSeconds reads a Retry-After that is a non-negative whole number of seconds.
// An HTTP date or anything else is ignored, and the caller backs off with jitter.
func RetryAfterSeconds(header string) (float64, bool) {
	text := PyStrip(header)
	if text == "" {
		return 0, false
	}
	seconds := 0.0
	for _, r := range text {
		if r < '0' || r > '9' {
			return 0, false
		}
		seconds = seconds*10 + float64(r-'0')
	}
	return seconds, true
}

// Rejection extracts an allowlisted label from a provider's 4xx body. Only the error code,
// the root of the named parameter and the error type are read; no text is copied out.
func Rejection(body []byte) string {
	parsed, err := ParseJSON(body)
	if err != nil {
		return "other_4xx"
	}
	failure, _ := parsed.Get("error")
	if failure.Kind != KindObject {
		return "other_4xx"
	}
	code, _ := failure.Get("code")
	prefix := ""
	switch code.Str {
	case "context_length_exceeded", "model_not_found":
		if code.Kind == KindString {
			return code.Str
		}
	case "unsupported_parameter":
		prefix = "unsupported"
	case "invalid_parameter", "invalid_value", "invalid_type":
		prefix = "invalid"
	}
	if prefix != "" && code.Kind == KindString {
		param, _ := failure.Get("param")
		return prefix + "_" + rejectedParam(param)
	}
	if kind, _ := failure.Get("type"); kind.Kind == KindString && kind.Str == "invalid_request_error" {
		return "invalid_request"
	}
	return "other_4xx"
}

func rejectedParam(param Value) string {
	if param.Kind != KindString {
		return "other"
	}
	for _, suffix := range []string{".file.file_id", ".file", ".file_id", ".image_url", ".image_url.url"} {
		if strings.HasSuffix(param.Str, suffix) {
			return "attachment"
		}
	}
	root, _, _ := strings.Cut(param.Str, "[")
	root, _, _ = strings.Cut(root, ".")
	switch root {
	case "model", "messages", "response_format", "reasoning_effort", "temperature", "tools", "stream":
		return root
	case "max_tokens", "max_completion_tokens":
		return "output_limit"
	case "prompt_cache_key", "prompt_cache_options":
		return "prompt_cache"
	case "tool_choice":
		return "tools"
	case "stream_options":
		return "stream"
	}
	return "other"
}
