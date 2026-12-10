package gatewaypolicy

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
)

// The methods below gather the configuration and switches a rule needs and call it. They
// add no decisions of their own.

// ResolveChat binds a chat-completions request to its lane and routes.
func (s *Snapshot) ResolveChat(body map[string]any) (rules.Resolved, *rules.Rejection) {
	return rules.ResolveChat(s.config, s.switches, body)
}

// ResolveEmbedding binds an embeddings request to its lane and route.
func (s *Snapshot) ResolveEmbedding(body map[string]any) (rules.ResolvedSingle, rules.EmbeddingRequest, *rules.Rejection) {
	return rules.ResolveEmbedding(s.config, body)
}

// ResolveSystemOne binds a decision-model request to its lane and route. questionOrder is
// QuestionOrder of the raw body.
func (s *Snapshot) ResolveSystemOne(body map[string]any, questionOrder []string) (rules.ResolvedSingle, rules.SystemOneRequest, *rules.Rejection) {
	return rules.ResolveSystemOne(s.config, body, questionOrder)
}

// Serve picks the route that serves a resolved chat request and checks Dream's capacity
// pin on it. The request is hashed only when a partial canary has to place it.
func (s *Snapshot) Serve(r rules.Resolved) (rules.Serving, *rules.Rejection) {
	var bucket float64
	if rules.NeedsCanaryBucket(r) {
		bucket = rules.CanaryBucket(r.Active.ID, r.Request.Messages, SHA256Hex)
	}
	serving, rejected := rules.SelectServing(r, bucket)
	if rejected != nil {
		return rules.Serving{}, rejected
	}
	if rejected := rules.DreamCapacityGate(s.config.PT, r.Lane, serving.Route); rejected != nil {
		return rules.Serving{}, rejected
	}
	return serving, nil
}

// NextStep decides what follows a failed provider attempt on route.
func (s *Snapshot) NextStep(r rules.Resolved, route rules.Route, attempt rules.Attempt) rules.Step {
	return rules.NextStep(s.config.PT, r, route, attempt)
}

// PlanCache applies the lane's cache policy to a provider request.
func (s *Snapshot) PlanCache(lane rules.Lane, ref rules.ProviderRef, request map[string]any) rules.CachePlan {
	return rules.PlanCache(s.config, s.switches, lane, ref, request, SHA256Hex)
}

// ScopeCacheKey binds a provider request's cache key to its owner; owner is
// rules.CacheOwnerScope of the caller.
func (s *Snapshot) ScopeCacheKey(request map[string]any, owner string) map[string]any {
	return rules.ScopeCacheKey(request, owner, SHA256Hex)
}

// EstimateCost prices one provider attempt from the rate cards.
func (s *Snapshot) EstimateCost(in rules.CostInput) rules.Estimate {
	return rules.EstimateCost(s.config.RateCards, s.config.ImageRateCards, in)
}

// ProactivityWorstCase is the most one budgeted attempt can cost at the rates in effect
// at the given time.
func (s *Snapshot) ProactivityWorstCase(ref rules.ProviderRef, at time.Time, serializedBytes, outputTokens int64, decisionModel bool) (microUSD int64, rateCardID, denied string) {
	card, found := rules.RateCardFor(s.config.RateCards, ref.Provider, ref.Model, at)
	microUSD, denied = rules.ProactivityWorstCase(card, found, serializedBytes, outputTokens, decisionModel)
	return microUSD, card.ID, denied
}

// AttemptPlan is the Vertex attempt for a request, or the failure that stops it.
func (s *Snapshot) AttemptPlan(facts rules.PlanFacts) (rules.PlannedAttempt, rules.FailureClass, bool) {
	return rules.AttemptPlan(s.config.PT, s.switches, facts)
}

// PlanBudget divides a request's time between scoped Flex and Standard.
func (s *Snapshot) PlanBudget(r rules.Resolved, route rules.Route, mode rules.CredentialMode, capped bool, callerBudgetMs int) rules.RequestBudget {
	facts := rules.FlexFacts{
		Lane: r.Lane, Provider: route.Primary, Primary: route.Primary, Mode: mode, Capped: capped,
		Forwarded: r.Request.Forwarded,
	}
	applies := rules.BackgroundFlexApplies(s.switches, s.config.PT, facts)
	return rules.PlanBudget(s.switches, r.Lane, route, callerBudgetMs, applies)
}
