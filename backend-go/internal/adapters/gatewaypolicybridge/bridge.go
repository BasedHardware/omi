// Package gatewaypolicybridge is where the gateway unit meets the policy plane
// (internal/gatewaypolicy: lane configuration, request validation, fallback eligibility,
// prices). It is the only package that may import both.
//
// The policy plane is not merged yet, so the bridge has one resolver: Unavailable, which
// refuses every request and reports not ready. A gateway without its policy must not guess
// a route or a price.
package gatewaypolicybridge

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
)

// Unavailable is the resolver of a gateway with no policy plane.
type Unavailable struct{}

var _ gateway.Resolver = Unavailable{}

const unavailableDetail = "llm gateway config is invalid"

func refused() *rules.Failure {
	return &rules.Failure{
		Code: rules.CodeInvalidRouteConfig, Class: rules.InvalidConfig, Message: "gateway policy plane is not wired",
	}
}

// Chat refuses.
func (Unavailable) Chat(rules.Value) (gateway.ChatPlan, *rules.Failure) {
	return gateway.ChatPlan{}, refused()
}

// Embedding refuses.
func (Unavailable) Embedding(rules.Value) (gateway.EmbeddingPlan, *rules.Failure) {
	return gateway.EmbeddingPlan{}, refused()
}

// Price never estimates: an attempt priced without a rate card is unpriced.
func (Unavailable) Price(gateway.ProviderRef, rules.Receipt, rules.UsageStatus, rules.Payer) rules.Priced {
	return rules.Priced{Status: rules.CostUnpriced, Basis: "policy_unavailable"}
}

// Ready reports not ready, with the detail Python gives for a configuration it can not load.
func (Unavailable) Ready() gateway.Readiness {
	return gateway.Readiness{MissingCredential: unavailableDetail}
}
