package rules

// Resolved is a chat request bound to its lane and the two routes that may serve it.
// On a Dream lane both routes carry the capacity mode the request was admitted for.
type Resolved struct {
	Lane          Lane
	Active        Route
	LastKnownGood Route
	Request       ChatRequest
}

// ResolvedSingle is an embeddings or decision-model request bound to its lane and its one route.
type ResolvedSingle struct {
	Lane  Lane
	Route Route
}

// IsAutoLane reports whether a model name is an auto-lane id. Provider model names are not
// routes.
func IsAutoLane(model string) bool {
	return len(model) >= len(lanePrefix) && model[:len(lanePrefix)] == lanePrefix
}

// requestModel is rows R1: the model field must be a non-blank string. It returns the
// trimmed name.
func requestModel(body map[string]any) (string, *Rejection) {
	model, ok := nonBlank(body["model"])
	if !ok {
		return "", invalidRequest("model is required", "model")
	}
	return pyTrim(model), nil
}

// lookupLane is rows R2 to R4 of the resolver table for one surface.
func lookupLane(c Config, model string, surface Surface) (Lane, *Rejection) {
	if !IsAutoLane(model) {
		return Lane{}, &Rejection{
			Code: CodeUnsupportedModel, Param: "model",
			Message: "provider model names are not direct routes in gateway v1: " + model,
		}
	}
	lane, ok := c.Lanes[model]
	if !ok {
		return Lane{}, &Rejection{Code: CodeModelNotFound, Param: "model", Message: "auto lane not found: " + model}
	}
	if lane.Surface != surface {
		return Lane{}, capabilityMismatch("unsupported lane surface: "+string(lane.Surface), "model")
	}
	return lane, nil
}

// ResolveChat binds a chat-completions request to its lane and routes. The configuration
// was validated at load, so a lane's route pointers always resolve and always match the
// lane: the request-time "invalid route config" outcomes of the Python resolver cannot occur.
func ResolveChat(c Config, sw Switches, body map[string]any) (Resolved, *Rejection) {
	model, rejected := requestModel(body)
	if rejected != nil {
		return Resolved{}, rejected
	}
	lane, rejected := lookupLane(c, model, OpenAIChatCompletions)
	if rejected != nil {
		return Resolved{}, rejected
	}
	request, rejected := ValidateChat(body, lane)
	if rejected != nil {
		return Resolved{}, rejected
	}
	resolved := Resolved{Lane: lane.clone(), Active: c.Routes[lane.ActiveRoute].clone(), LastKnownGood: c.Routes[lane.LastKnownGood].clone(), Request: request}
	if !lane.Traits.Dream {
		return resolved, nil
	}
	mode, rejected := dreamMode(sw, body)
	if rejected != nil {
		return Resolved{}, rejected
	}
	resolved.Active = withDreamMode(resolved.Active, mode)
	resolved.LastKnownGood = withDreamMode(resolved.LastKnownGood, mode)
	return resolved, nil
}

// dreamMode is rows R8 to R10: Dream runs on reserved capacity unless the backend asserts
// an allowlisted owner and the on-demand switch is on.
func dreamMode(sw Switches, body map[string]any) (DreamMode, *Rejection) {
	google := map[string]any{}
	if raw, present := body["google"]; present {
		object, ok := asObject(raw)
		if !ok {
			return "", invalidRequest("Dream google options must be a mapping", "google")
		}
		google = object
	}
	mode := DreamReserved
	if raw, present := google["dream_capacity_mode"]; present {
		switch raw {
		case string(DreamReserved):
		case string(DreamOnDemand):
			mode = DreamOnDemand
		default:
			return "", invalidRequest("invalid Dream capacity mode", "google.dream_capacity_mode")
		}
	}
	if mode == DreamOnDemand && (google["dream_owner_allowlisted"] != true || !sw.DreamOnDemand) {
		return "", invalidRequest("Dream on-demand is disabled or owner is not allowlisted", "google")
	}
	return mode, nil
}

func withDreamMode(route Route, mode DreamMode) Route {
	route.DreamMode = mode
	route.ReservedCapacityOnly = mode == DreamReserved
	return route
}

// ResolveEmbedding binds an embeddings request to its lane and active route. The request
// is validated after the lane is found.
func ResolveEmbedding(c Config, body map[string]any) (ResolvedSingle, EmbeddingRequest, *Rejection) {
	model, rejected := requestModel(body)
	if rejected != nil {
		return ResolvedSingle{}, EmbeddingRequest{}, rejected
	}
	lane, rejected := lookupLane(c, model, OpenAIEmbeddings)
	if rejected != nil {
		return ResolvedSingle{}, EmbeddingRequest{}, rejected
	}
	request, rejected := ValidateEmbedding(body)
	if rejected != nil {
		return ResolvedSingle{}, EmbeddingRequest{}, rejected
	}
	return ResolvedSingle{Lane: lane.clone(), Route: c.Routes[lane.ActiveRoute].clone()}, request, nil
}

// ResolveSystemOne binds a decision-model request to its lane and active route. Unlike the
// other surfaces, the body is validated before the lane is looked up, so a malformed body
// wins over an unknown lane. questionOrder is the order of the keys of "questions" in the
// request.
func ResolveSystemOne(c Config, body map[string]any, questionOrder []string) (ResolvedSingle, SystemOneRequest, *Rejection) {
	request, rejected := ValidateSystemOne(body, questionOrder)
	if rejected != nil {
		return ResolvedSingle{}, SystemOneRequest{}, rejected
	}
	lane, rejected := lookupLane(c, request.Model, OpenRouterSystemOne)
	if rejected != nil {
		return ResolvedSingle{}, SystemOneRequest{}, rejected
	}
	return ResolvedSingle{Lane: lane.clone(), Route: c.Routes[lane.ActiveRoute].clone()}, request, nil
}

// Serving is the route that receives live traffic for a resolved request, and why.
type Serving struct {
	Route Route
	Class ServingClass
	// IsLKG is true when the last-known-good route serves because the active route may not.
	IsLKG bool
}

// canaryFull is the percentage at which a canary route takes all traffic.
const canaryFull = 100.0

// eligibleToServe reports whether a route's rollout admits this request. bucket is the
// request's stable position in [0, 100); it is consulted only for a partial canary.
func eligibleToServe(route Route, bucket float64) bool {
	switch route.Rollout.Stage {
	case StageShadow, StageDisabled:
		return false
	case StageCanary:
		if route.Rollout.Percent < canaryFull {
			return bucket < route.Rollout.Percent
		}
	case StageActive:
	}
	return route.Rollout.Percent > 0
}

// NeedsCanaryBucket reports whether SelectServing will read the bucket, so the caller can
// skip hashing the request when it will not.
func NeedsCanaryBucket(r Resolved) bool {
	return r.Active.Rollout.Stage == StageCanary && r.Active.Rollout.Percent < canaryFull
}

// SelectServing picks the route that serves the request. A shadow, disabled or
// out-of-bucket active route hands the request to the last-known-good route; a Dream lane
// has no such hand-off and is refused instead.
func SelectServing(r Resolved, bucket float64) (Serving, *Rejection) {
	eligible := eligibleToServe(r.Active, bucket)
	if r.Lane.Traits.Dream {
		if !eligible {
			return Serving{}, dreamUnavailable("Dream route is not active")
		}
		return Serving{Route: r.Active, Class: activeClass(r.Active)}, nil
	}
	if !eligible {
		return Serving{Route: r.LastKnownGood, Class: ServedLKG, IsLKG: true}, nil
	}
	return Serving{Route: r.Active, Class: activeClass(r.Active)}, nil
}

func activeClass(route Route) ServingClass {
	if route.Rollout.Stage == StageCanary {
		return ServedCanary
	}
	return ServedActive
}

func dreamUnavailable(message string) *Rejection {
	return &Rejection{Code: CodeProviderFailure, FailureClass: ReservedCapacityUnavailable, Message: message}
}

// DreamCapacityGate refuses a Dream route whose provider, model or capacity mode is not the
// one Dream is pinned to. It runs on the serving route before any provider call.
func DreamCapacityGate(pt PTPolicy, lane Lane, route Route) *Rejection {
	if !lane.Traits.Dream {
		return nil
	}
	pinned := route.Primary == ProviderRef{Provider: gemini, Model: pt.DreamModel}
	modeKnown := route.DreamMode == DreamReserved || route.DreamMode == DreamOnDemand
	if !pinned || !modeKnown || route.ReservedCapacityOnly != (route.DreamMode == DreamReserved) {
		return dreamUnavailable("Dream capacity route unavailable")
	}
	return nil
}

// CheckCredentials refuses a request whose credentials the serving route does not accept.
// A service-forwarded BYOK key is accepted on any route that does not promise to fall back
// to Omi-paid capacity; every other context must match the route's mode.
func CheckCredentials(route Route, mode CredentialMode, source CredentialSource) *Rejection {
	if mode == BYOK && source == ServiceForwardedBYOK {
		if route.Credential.AllowBYOKToOmiPaidFallback {
			return invalidRouteConfig("route "+route.ID+" must not allow BYOK to Omi-paid fallback", "")
		}
		return nil
	}
	if route.Credential.Mode != mode {
		return invalidRouteConfig("route "+route.ID+" credential mode does not match request context", "")
	}
	return nil
}
