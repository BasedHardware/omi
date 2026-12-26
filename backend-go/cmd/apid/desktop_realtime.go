package main

import (
	"os"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/usagequotastore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func (b *batch) desktopRealtime() (apix.Unit, error) {
	if b.docs == nil {
		return chatextras.Realtime(chatextras.Ports{}), nil
	}
	c := clock.System{}
	mint := chatextrasstore.Mint{OpenAI: strings.TrimSpace(os.Getenv("OPENAI_API_KEY")), Gemini: strings.TrimSpace(os.Getenv("GEMINI_API_KEY"))}
	return chatextras.Realtime(chatextras.Ports{Clock: c, Store: &chatextrasstore.Store{DB: b.docs, Clock: c}, Billing: chatextrasstore.DesktopQuota{Reader: usagequotastore.New(b.docs, c)}, Mint: mint, OpenAI: mint.OpenAI != "", Gemini: mint.Gemini != ""}), nil
}
