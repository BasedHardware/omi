package main

import (
	"os"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func desktopChatRoute() string {
	value := func(key string) string { return strings.ToLower(strings.TrimSpace(os.Getenv(key))) }
	pin := value("OMI_LLM_CHAT_AGENT_ROUTE")
	feature := slices.Contains([]string{"gateway", "1", "true", "yes"}, value("OMI_LLM_GATEWAY_FEATURE_MODE"))
	if !feature && pin == "" || slices.Contains([]string{"direct", "off", "0", "false", "no"}, pin) {
		if value("STT_CAP_DISPATCH_ENFORCEMENT") != "true" {
			return "direct"
		}
		return ""
	}
	if feature && slices.Contains([]string{"1", "true", "yes"}, value("OMI_LLM_GATEWAY_ALLOW_PROD_FEATURE_MODE")) && slices.Contains([]string{"", "gateway", "1", "true", "yes", "luna", "on"}, pin) {
		return "gateway"
	}
	return ""
}

func (b *batch) desktopChat() (apix.Unit, error) {
	c := clock.System{}
	p := chatextras.ManagedChat{BYOK: userstail.BYOKHeaders(), Clock: c}
	if b.docs == nil {
		return p.Unit(), nil
	}
	switch desktopChatRoute() {
	case "gateway":
		g, err := desktopGateway(c)
		if err != nil {
			return apix.Unit{}, err
		}
		p.Gateway = g
	case "direct":
		key := strings.TrimSpace(os.Getenv("ANTHROPIC_API_KEY"))
		if key == "" {
			return p.Unit(), nil
		}
		p.Direct = true
		p.Gateway = chatextrasstore.Messages{Clock: c, Key: key}
	default:
		return p.Unit(), nil
	}
	store := &chatextrasstore.Store{DB: b.docs, Redis: b.redis, Clock: c}
	p.Store = store
	p.NewID = store.NewID
	p.Billing = chatextrasstore.DesktopQuota{Reader: usagequotastore.New(b.docs, c)}
	return p.Unit(), nil
}

func desktopGateway(c clock.Clock) (*chatextrasstore.ChatGateway, error) {
	token := strings.TrimSpace(os.Getenv("OMI_LLM_GATEWAY_SERVICE_TOKEN"))
	if token == "" {
		token = strings.TrimSpace(os.Getenv("LLM_GATEWAY_SERVICE_TOKEN"))
	}
	return chatextrasstore.NewChatGateway(strings.TrimSpace(os.Getenv("OMI_LLM_GATEWAY_URL")), token, c)
}
