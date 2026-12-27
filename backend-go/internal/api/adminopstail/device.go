package adminopstail

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// Decoder and storage exceptions escape the Python route as plain 500s.
var errBundleInternal = &apix.Error{
	Status: 500, Reason: "ops_unavailable", Raw: []byte("Internal Server Error"),
	Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"},
}

func bundleError(err error) *apix.Error {
	if known, ok := errors.AsType[*apix.Error](err); ok {
		return known
	}
	return errBundleInternal
}

func deviceUpload() endpoint {
	return endpoint{"bundle", "POST", "/v1/mobile/device-diagnostics", apix.AuthFirebaseUser, apix.DomainMetrics}
}

// DeviceDiagnostics mounts only the user upload. The storage port checks both owner gates.
func DeviceDiagnostics(upload func(context.Context, apix.Call, []byte) (string, error)) apix.Unit {
	e := deviceUpload()
	p := e.policy()
	p.AuthActivity = apix.AuthWithActivityHooks
	route := apix.Route{Method: e.method, Pattern: e.path, Policy: p}
	if upload != nil {
		route.Handle = e.handle(func(ctx context.Context, c apix.Call, q request) (apix.Output, error) {
			ticket, err := upload(ctx, c, q.payload)
			if err != nil {
				return apix.Output{}, bundleError(err)
			}
			return apix.Output{Status: 201, Body: Object{"ticket": ticket}}, nil
		})
	}
	return apix.Unit{Name: "device-diagnostics", Reasons: []apix.Reason{"ops_unavailable"}, Routes: []apix.Route{route}}
}
