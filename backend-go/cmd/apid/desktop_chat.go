package main

import (
	"os"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) desktopChat() (apix.Unit, error) {
	c := clock.System{}
	p := chatextras.ManagedChat{BYOK: userstail.BYOKHeaders()}
	if b.docs == nil {
		return p.Unit(), nil
	}
	if os.Getenv("OMI_LLM_GATEWAY_FEATURE_MODE") != "gateway" || os.Getenv("OMI_LLM_CHAT_AGENT_ROUTE") != "gateway" || os.Getenv("OMI_LLM_GATEWAY_ALLOW_PROD_FEATURE_MODE") != "true" || strings.EqualFold(os.Getenv("STT_CAP_DISPATCH_ENFORCEMENT"), "true") {
		// Outside managed gateway mode the handler refuses before metering.
		return p.Unit(), nil
	}
	g, err := desktopGateway(c)
	if err != nil {
		return apix.Unit{}, err
	}
	p.Gateway = g
	store := &chatextrasstore.Store{DB: b.docs, Redis: b.redis, Clock: c}
	p.Store = store
	p.NewID = store.NewID
	p.Billing = usagequotastore.New(b.docs, c)
	return p.Unit(), nil
}

func desktopGateway(c clock.Clock) (*chatextrasstore.ChatGateway, error) {
	token := strings.TrimSpace(os.Getenv("OMI_LLM_GATEWAY_SERVICE_TOKEN"))
	if token == "" {
		token = strings.TrimSpace(os.Getenv("LLM_GATEWAY_SERVICE_TOKEN"))
	}
	return chatextrasstore.NewChatGateway(strings.TrimSpace(os.Getenv("OMI_LLM_GATEWAY_URL")), token, c)
}
