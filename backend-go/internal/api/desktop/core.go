package desktop

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/api/desktop/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const serviceName = "omi-desktop-backend"

func health(cfg Config) apix.Output {
	body := map[string]any{
		"status": "healthy", "service": serviceName, "version": "0.1.0",
		"chat_contract_version": "1", "runtime_implementation": "go",
		"backend_release_sha": nil,
	}
	if cfg.FallbackBackendSHA != "" {
		body["backend_release_sha"] = cfg.FallbackBackendSHA
	}
	for name, value := range map[string]*string{
		"release_tag": cfg.ReleaseTag, "release_sha": cfg.ReleaseSHA, "release_channel": cfg.ReleaseChannel,
		"backend_release_sha": cfg.BackendReleaseSHA, "backend_release_channel": cfg.BackendReleaseChannel,
	} {
		if value != nil {
			body[name] = *value
		}
	}
	return apix.Output{Body: body}
}

func appleAssociation() apix.Output {
	return apix.Output{Raw: []byte{}, Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
}

func readiness(probe RedisReadiness) apix.HandlerFunc {
	return apix.Typed(noInput, func(ctx context.Context, call apix.Call, _ struct{}) (rules.ProbeResult, error) {
		if probe == nil {
			return rules.ProbeUnconfigured, nil
		}
		return probe.Ping(ctx, call), nil
	}, encodeReadiness)
}

type readinessBody struct {
	Status  string            `json:"status"`
	Service string            `json:"service"`
	Redis   rules.RedisStatus `json:"redis"`
}

func encodeReadiness(probe rules.ProbeResult) apix.Output {
	body := readinessBody{Status: "ready", Service: serviceName, Redis: rules.Readiness(probe)}
	if probe == rules.ProbeReady {
		return apix.Output{Body: body}
	}
	body.Status = "not_ready"
	return apix.Output{Status: 503, Body: body, Reason: reasonRedisNotReady}
}
