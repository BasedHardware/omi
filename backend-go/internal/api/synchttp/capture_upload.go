package synchttp

import (
	"context"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// CaptureUploadName owns reconstruction up to the shared sync intake.
const CaptureUploadName = "synchttp-capture-upload"

// CaptureUploadUnit reconstructs one file before handing it to sync intake.
func CaptureUploadUnit(p Ports, recoverFile func(context.Context, apix.Call, Sparse, []byte) ([]byte, error), submit func(context.Context, apix.Call, string, []byte) error) apix.Unit {
	policy := routePolicy("POST", sparse)
	policy.RateLimit = apix.RateLimit{Name: coveragePolicy, Subject: apix.SubjectUID, Max: 60, Window: time.Minute, Outage: apix.OutageRefuse}
	policy.AuthActivity = apix.AuthWithActivityHooks
	policy.StreamUpload = true
	handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			files, o := parts(in, true)
			if o.Status != 0 {
				return o, nil
			}
			if o = p.expand(ctx, c, in, files, recoverFile); o.Status != 0 {
				return o, nil
			}
			if err := submit(ctx, c, files[0].Name, files[0].data); err != nil {
				return output{}, err
			}
			return output{ForwardUpload: true}, nil
		}, func(o output) output { return o })
	return apix.Unit{Name: CaptureUploadName, Reasons: []apix.Reason{"sync_response"}, Routes: []apix.Route{{Method: "POST", Pattern: sparse, Policy: policy, Handle: handle, Refused: p.settle}}}
}
