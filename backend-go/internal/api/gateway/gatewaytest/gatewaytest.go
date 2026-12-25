// Package gatewaytest is a table-driven stand-in for the gateway's policy plane, for tests
// only. The real plane (lane configuration, validation, fallback eligibility, prices) is
// internal/gatewaypolicy; this stand-in knows nothing of it and proves nothing about it.
package gatewaytest

import (
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
)

// Lane is one row of the table: where a model name goes.
type Lane struct {
	Provider, Model string
	// Fallbacks are tried in order after a failure in TryNextOn.
	Fallbacks   []gateway.ProviderRef
	TryNextOn   []rules.FailureClass
	MaxAttempts int
	Timeout     time.Duration
	// LKG, when set, is the last-known-good provider tried after a failure in LKGOn.
	LKG   *gateway.ProviderRef
	LKGOn []rules.FailureClass
	// BYOK marks a lane whose route is paid by the caller's own key.
	BYOK bool
}

// Resolver answers from Lanes. Prices are MicroUSDPerToken times the total tokens.
type Resolver struct {
	Lanes            map[string]Lane
	MicroUSDPerToken int64
	// NotReady is returned as the missing-credential detail of Ready.
	NotReady string
}

var _ gateway.Resolver = Resolver{}

func (r Resolver) lane(body rules.Value) (string, Lane, *rules.Failure) {
	model, _ := body.Get("model")
	name, ok := model.Text()
	if !ok || name == "" {
		failure := rules.InvalidRequest("model is required", "model")
		return "", Lane{}, &failure
	}
	lane, ok := r.Lanes[name]
	if !ok {
		return "", Lane{}, &rules.Failure{
			Code: rules.CodeModelNotFound, Message: "auto lane not found: " + name, Param: "model", HasParam: true,
		}
	}
	return name, lane, nil
}

func (l Lane) route(id string, body rules.Value, refs []gateway.ProviderRef) gateway.PlanRoute {
	route := gateway.PlanRoute{ArtifactID: id, MaxAttempts: l.MaxAttempts, Timeout: l.Timeout, PaidBy: gateway.OmiPaid}
	if l.BYOK {
		route.PaidBy = gateway.BYOK
	}
	if route.Timeout == 0 {
		route.Timeout = time.Minute
	}
	for _, ref := range refs {
		route.Steps = append(route.Steps, gateway.Step{Ref: ref, Request: body.With("model", rules.String(ref.Model)), TryNextOn: l.TryNextOn})
	}
	return route
}

// Chat resolves a chat request.
func (r Resolver) Chat(body rules.Value, _ gateway.ChatOptions) (gateway.ChatPlan, *rules.Failure) {
	name, lane, failure := r.lane(body)
	if failure != nil {
		return gateway.ChatPlan{}, failure
	}
	refs := append([]gateway.ProviderRef{{Provider: lane.Provider, Model: lane.Model}}, lane.Fallbacks...)
	plan := gateway.ChatPlan{LaneID: name, Model: name, Serving: lane.route("route-"+name, body, refs), LKGOn: lane.LKGOn}
	if lane.LKG != nil {
		plan.LastKnownGood, plan.HasLKG = lane.route("route-"+name+"-lkg", body, []gateway.ProviderRef{*lane.LKG}), true
	}
	stream, _ := body.Get("stream")
	plan.Stream = stream.Kind == rules.KindBool && stream.Bool
	return plan, nil
}

// Embedding resolves an embeddings request.
func (r Resolver) Embedding(body rules.Value) (gateway.EmbeddingPlan, *rules.Failure) {
	name, lane, failure := r.lane(body)
	if failure != nil {
		return gateway.EmbeddingPlan{}, failure
	}
	input, _ := body.Get("input")
	if _, message, param := rules.EmbeddingInputs(input); message != "" {
		failure := rules.InvalidRequest(message, param)
		return gateway.EmbeddingPlan{}, &failure
	}
	refs := []gateway.ProviderRef{{Provider: lane.Provider, Model: lane.Model}}
	return gateway.EmbeddingPlan{LaneID: name, Route: lane.route("route-"+name, body, refs)}, nil
}

// Price charges confirmed company-paid usage by the token.
func (r Resolver) Price(_ gateway.ProviderRef, receipt rules.Receipt, status rules.UsageStatus, payer rules.Payer) rules.Priced {
	switch {
	case payer == rules.PayerBYOK:
		return rules.Priced{Status: rules.CostNotOmi, Basis: "test_table"}
	case status != rules.UsageConfirmed:
		return rules.Priced{Status: rules.CostIndeterminate, Basis: "test_table"}
	}
	return rules.Priced{
		Status: rules.CostEstimated, MicroUSD: receipt.Usage.TotalTokens * r.MicroUSDPerToken, HasCost: true,
		RateCardID: "test-card", Basis: "test_table",
	}
}

// Ready reports the table.
func (r Resolver) Ready() gateway.Readiness {
	out := gateway.Readiness{MissingCredential: r.NotReady, RouteArtifactCount: len(r.Lanes), ChatProvider: "openai"}
	for name := range r.Lanes {
		out.Lanes = append(out.Lanes, name)
	}
	return out
}
