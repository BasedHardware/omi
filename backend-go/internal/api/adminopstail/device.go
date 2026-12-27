package adminopstail

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Non-ASCII base64 and Python decoder limits escape the route as plain 500s.
var errBundleInternal = fault(500, "Internal Server Error")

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
		handle := e.handle(func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			ticket, err := upload(ctx, c, q.payload)
			if err != nil {
				return apix.Output{}, err
			}
			return apix.Output{Status: 201, Body: Object{"ticket": ticket}}, nil
		})
		route.Handle = func(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
			out, err := handle(ctx, c, in)
			if errors.Is(err, errBundleInternal) {
				return apix.Output{Status: 500, Reason: "ops_unavailable", Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}, Raw: []byte("Internal Server Error")}, nil
			}
			return out, err
		}
	}
	return apix.Unit{Name: "device-diagnostics", Reasons: []apix.Reason{"ops_unavailable"}, Routes: []apix.Route{route}}
}
