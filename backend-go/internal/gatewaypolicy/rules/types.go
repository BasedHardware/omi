// Package rules holds the LLM gateway's policy decisions as pure functions.
//
// Nothing here reads a clock, an environment variable, a file or a network. The caller
// gathers the facts (the configuration snapshot, the request, the failure that happened,
// the time), calls a rule, and performs what the rule decided. Every rule is compared with
// the Python function it replaces by the vectors under ../testdata/vectors.
package rules

// FailureClass says why a provider attempt did not produce a response. The set is closed:
// a value outside it cannot be built from configuration or from a request.
type FailureClass string

// The failure classes of backend/llm_gateway/gateway/schemas.py.
const (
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

// FailureClasses lists every failure class once.
func FailureClasses() []FailureClass {
	return []FailureClass{
		TimeoutBeforeOutput, Provider402OmiPaid, Provider429OmiPaid, ReservedCapacityUnavailable,
		Provider5xxOmiPaid, ProviderInvalidRequest, BYOKAuth, BYOKQuota, BYOKRateLimit,
		BYOKUnsupportedProvider, MissingBYOKKey, CapabilityMismatch, InvalidConfig,
	}
}

// ParseFailureClass turns a wire name into a failure class. An unknown name is refused;
// there is no default.
func ParseFailureClass(name string) (FailureClass, bool) {
	for _, known := range FailureClasses() {
		if string(known) == name {
			return known, true
		}
	}
	return "", false
}

// CredentialMode says who pays for a provider call.
type CredentialMode string

// The credential modes.
const (
	OmiPaid CredentialMode = "omi_paid"
	BYOK    CredentialMode = "byok"
)

// CredentialSource says where the credentials of a request came from.
type CredentialSource string

// The credential sources of backend/llm_gateway/idempotency_request.py.
const (
	OmiManaged           CredentialSource = "omi_managed"
	ServiceForwardedBYOK CredentialSource = "service_forwarded_byok"
	InternalKeyReference CredentialSource = "internal_key_reference"
)

// Surface is the API shape a lane serves.
type Surface string

// The surfaces.
const (
	OpenAIChatCompletions Surface = "openai.chat_completions"
	AnthropicMessages     Surface = "anthropic.messages"
	OpenAIEmbeddings      Surface = "openai.embeddings"
	OpenRouterSystemOne   Surface = "openrouter.systemone"
)

// StructuredOutput is the strongest structured-output mode a lane supports.
type StructuredOutput string

// The structured-output modes.
const (
	StructuredNone StructuredOutput = "none"
	JSONObject     StructuredOutput = "json_object"
	JSONSchema     StructuredOutput = "json_schema"
)

// RolloutStage is how much live traffic a route artifact may receive.
type RolloutStage string

// The rollout stages.
const (
	StageDisabled RolloutStage = "disabled"
	StageShadow   RolloutStage = "shadow"
	StageCanary   RolloutStage = "canary"
	StageActive   RolloutStage = "active"
)

// ServingClass says why the terminal provider served a request.
type ServingClass string

// The serving classes.
const (
	ServedActive         ServingClass = "active"
	ServedCanary         ServingClass = "canary"
	ServedLKG            ServingClass = "lkg"
	ServedActualFallback ServingClass = "actual_fallback"
)

// CacheMode is a lane's prompt-cache default.
type CacheMode string

// The cache modes.
const (
	CacheExplicit CacheMode = "explicit"
	CacheImplicit CacheMode = "implicit"
	CacheOff      CacheMode = "off"
)

// DreamMode is the capacity a Dream route may use. DreamNone marks a route that is not Dream's.
type DreamMode string

// The Dream capacity modes.
const (
	DreamNone     DreamMode = "none"
	DreamReserved DreamMode = "reserved"
	DreamOnDemand DreamMode = "on_demand"
)

// BackgroundFlexGate names the switch that admits a lane to scoped background Flex.
type BackgroundFlexGate string

// The background Flex gates.
const (
	FlexGateNone          BackgroundFlexGate = "none"
	FlexGateFlexFirst     BackgroundFlexGate = "flex_first_lanes"
	FlexGateOutlineSwitch BackgroundFlexGate = "outline_switch"
	FlexGateSummarySwitch BackgroundFlexGate = "summary_switch"
)

// ErrorCode is the gateway's error vocabulary, as sent to callers.
type ErrorCode string

// The error codes of backend/llm_gateway/gateway/errors.py.
const (
	CodeInvalidRequest         ErrorCode = "invalid_request"
	CodeModelNotFound          ErrorCode = "model_not_found"
	CodeUnsupportedModel       ErrorCode = "unsupported_model"
	CodeCapabilityNotSupported ErrorCode = "capability_not_supported"
	CodeInvalidRouteConfig     ErrorCode = "invalid_route_config"
	// CodeKeyFailure is Python's credential_failure: the key the request ran on was refused.
	CodeKeyFailure              ErrorCode = "credential_failure"
	CodeProviderRequestRejected ErrorCode = "provider_request_rejected"
	CodeProviderFailure         ErrorCode = "provider_failure"
)

// Phase says whether any output has reached the caller.
type Phase uint8

// The phases of a request.
const (
	// BeforeOutput means no byte of the answer has been sent.
	BeforeOutput Phase = iota + 1
	// AfterOutput means part of the answer was sent; no other provider may answer.
	AfterOutput
)

// Rejection is a refused request: what the Python gateway raises as a GatewayError.
// FailureClass is empty when the Python error carries none.
type Rejection struct {
	Code         ErrorCode
	FailureClass FailureClass
	Param        string
	Message      string
}

func invalidRequest(message, param string) *Rejection {
	return &Rejection{Code: CodeInvalidRequest, Param: param, Message: message}
}

func capabilityMismatch(message, param string) *Rejection {
	return &Rejection{Code: CodeCapabilityNotSupported, FailureClass: CapabilityMismatch, Param: param, Message: message}
}

func invalidRouteConfig(message, param string) *Rejection {
	return &Rejection{Code: CodeInvalidRouteConfig, FailureClass: InvalidConfig, Param: param, Message: message}
}
