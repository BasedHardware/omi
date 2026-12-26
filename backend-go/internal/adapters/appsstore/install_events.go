package appsstore

import (
	"strings"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/api/telemetry/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/productevents"
)

// InstallEvents uses the same closed client labels and build cap as product_metrics.py, on the
// registry's shared omi_product_event_total.
func InstallEvents(reg *prometheus.Registry) (func(apix.Input, string), error) {
	if reg == nil {
		return func(apix.Input, string) {}, nil
	}
	events, err := productevents.For(reg)
	if err != nil {
		return nil, err
	}
	return func(in apix.Input, op string) {
		kind := clientKind(in.Header("X-App-Platform"), in.Header("User-Agent"))
		build := rules.AppBuild(in.Header("X-App-Build"), in.Header("X-App-Version"))
		events.Inc("app_enabled", kind, build, "none", "none", op)
	}, nil
}

func clientKind(platform, agent string) string {
	switch strings.ToLower(strings.TrimSpace(platform)) {
	case "ios":
		return "mobile_ios"
	case "android":
		return "mobile_android"
	case "macos":
		return "desktop_macos"
	case "linux":
		return "desktop_linux"
	case "windows":
		return "desktop_windows"
	case "desktop":
		return "desktop_unknown_os"
	case "mobile":
		return "dart_mobile_unknown_os"
	case "web":
		return "web"
	case "":
		ua := []rune(strings.ToLower(strings.TrimSpace(agent)))
		agent = string(ua[:min(len(ua), 256)])
		switch {
		case strings.Contains(agent, "openai/js"):
			return "pi_mono_unknown_os"
		case strings.Contains(agent, "cfnetwork/") || strings.Contains(agent, "darwin/"):
			return "desktop_macos"
		case strings.Contains(agent, "electron/") && strings.Contains(agent, "windows"):
			return "desktop_windows"
		case strings.HasPrefix(agent, "dart/") || strings.Contains(agent, "dart:io"):
			return "dart_mobile_unknown_os"
		}
	}
	return "unknown"
}
