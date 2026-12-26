package adminopstail

import (
	"context"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func deviceUpload() endpoint {
	return endpoint{"bundle", "POST", "/v1/mobile/device-diagnostics", apix.AuthFirebaseUser, apix.DomainMetrics}
}

// DeviceDiagnostics mounts only the user upload. The storage port checks both owner gates.
func DeviceDiagnostics(upload func(context.Context, apix.Call, []byte) (string, error)) apix.Unit {
	e := deviceUpload()
	p := e.policy()
	p.JSONBody = true
	p.AuthActivity = apix.AuthWithActivityHooks
	route := apix.Route{Method: e.method, Pattern: e.path, Policy: p}
	if upload != nil {
		route.Handle = e.handle(func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			ticket, err := upload(ctx, c, q.payload)
			if err != nil {
				return apix.Output{}, err
			}
			return apix.Output{Status: 201, Body: Object{"ticket": ticket}}, nil
		})
	}
	return apix.Unit{Name: "device-diagnostics", Reasons: []apix.Reason{"ops_unavailable"}, Routes: []apix.Route{route}}
}

func chunkUpload() endpoint {
	return endpoint{"chunk", "POST", "/v1/mobile/chunk-diagnostics", apix.AuthFirebaseUser, apix.DomainMetrics}
}

// ChunkDiagnostics exposes only technical report submission.
func ChunkDiagnostics(ports Ports) apix.Unit {
	e := chunkUpload()
	p := e.policy()
	p.AuthActivity = apix.AuthWithActivityHooks
	route := apix.Route{Method: e.method, Pattern: e.path, Policy: p}
	if ports.Diagnostics != nil {
		route.Handle = e.handle(ports.upload)
	}
	return apix.Unit{Name: "chunk-diagnostics", Reasons: []apix.Reason{"ops_unavailable"}, Routes: []apix.Route{route}}
}
