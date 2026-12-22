package gatewaypolicybridge

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
)

func TestWithoutAPolicyPlaneEveryRequestIsRefusedAndNothingIsPriced(t *testing.T) {
	t.Parallel()
	var resolver Unavailable
	body, err := rules.ParseJSON([]byte(`{"model":"omi:auto:conv-structure"}`))
	if err != nil {
		t.Fatal(err)
	}
	if _, failure := resolver.Chat(body, gateway.ChatOptions{}); failure == nil || failure.Code != rules.CodeInvalidRouteConfig {
		t.Fatalf("chat: %+v", failure)
	}
	if _, failure := resolver.Embedding(body); failure == nil || rules.Status(*failure) < 500 {
		t.Fatalf("embedding must fail as a server fault, got %+v", failure)
	}
	priced := resolver.Price(gateway.ProviderRef{}, rules.Receipt{}, rules.UsageConfirmed, rules.PayerOmi)
	if priced.Status != rules.CostUnpriced || priced.HasCost {
		t.Fatalf("an attempt was priced without a rate card: %+v", priced)
	}
	if resolver.Ready().MissingCredential == "" {
		t.Fatal("a gateway with no policy plane reported ready")
	}
}
