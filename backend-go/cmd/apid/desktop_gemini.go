package main

import (
	"os"
	"slices"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/chatextrasstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func pinnedDesktopProxy(pin string) bool {
	if pin != chatextras.Flash && pin != chatextras.Flash38 {
		return false
	}
	if strings.TrimSpace(os.Getenv("OMI_VERTEX_RESERVATION_STATES")) != "" || os.Getenv("CLOUD_SCREEN_VECTORS_EMBED_REFUSAL_ENABLED") == "false" {
		return false
	}
	for _, key := range []string{"STT_CAP_DISPATCH_ENFORCEMENT", "LADDER_V1_RETIRE_PRO_ALIAS_ENABLED", "LADDER_V1_PRO_GATES_ENABLED"} {
		if strings.EqualFold(strings.TrimSpace(os.Getenv(key)), "true") {
			return false
		}
	}
	for _, plan := range []string{"PLUS", "PRO", "ARCHITECT"} {
		for _, period := range []string{"MONTH", "YEAR"} {
			if strings.TrimSpace(os.Getenv("LADDER_V1_"+plan+"_"+period+"_PRICE_ID")) != "" {
				return false
			}
		}
	}
	return true
}

func (b *batch) desktopGemini() (apix.Unit, error) {
	p := chatextras.Gemini{BYOK: userstail.BYOKHeaders(), Pin: strings.TrimSpace(os.Getenv("OMI_VERTEX_PT_MODEL"))}
	if b.docs == nil || !pinnedDesktopProxy(p.Pin) {
		return p.Unit(), nil
	}
	wall := clock.System{}
	gateway, err := desktopGateway(wall)
	if err != nil {
		return apix.Unit{}, err
	}
	project, ok := os.LookupEnv("OMI_VERTEX_RESERVATION_PROJECT")
	if !ok {
		project = os.Getenv("GOOGLE_CLOUD_PROJECT")
	}
	p.Provider = gateway
	p.Store = chatextrasstore.GeminiStore{Store: &chatextrasstore.Store{DB: b.docs, Redis: b.redis, Clock: wall}, Project: project, TargetLocation: os.Getenv("OMI_VERTEX_PT_TARGET_LOCATION")}
	value := func(key string) string { return strings.ToLower(strings.TrimSpace(os.Getenv(key))) }
	off := func(key string) bool { return slices.Contains([]string{"off", "no", "false", "0"}, value(key)) }
	build := func(key string) int {
		raw := value(key)
		n, e := strconv.Atoi(raw)
		if e != nil || n < 1 || strconv.Itoa(n) != raw {
			return 0
		}
		return n
	}
	p.DisableOptIn = off("OMI_DESKTOP_SCREEN_TASK_OPTIN_ONLY")
	p.DisableFlex = off("OMI_ASYNC_JOB_FLEX") || off("LLM_GATEWAY_BACKGROUND_FLEX_RETRY")
	p.EnableOCR = slices.Contains([]string{"true", "1", "on", "yes"}, value("OMI_DESKTOP_OCR_EMBED_ENABLED"))
	p.Stopped = slices.Contains([]string{"true", "1", "on"}, value("SCREEN_TASK_STOP"))
	p.MinimumBuild = build("SCREEN_TASK_MIN_MACOS_BUILD")
	p.LegacyBuild = build("OMI_VERTEX_LEGACY_TASK_MIN_CAPABLE_MACOS_BUILD")
	return p.Unit(), nil
}
