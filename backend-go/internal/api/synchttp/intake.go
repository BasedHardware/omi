package synchttp

import (
	"context"
	"errors"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// UploadName is the write-only binding for externally pinned Go Batch owners.
const UploadName = "synchttp-upload"

// UploadIntake owns custody from the original bytes through the committed
// session manifest. The slices are borrowed only for the duration of Submit.
type UploadIntake interface {
	Preflight(context.Context, apix.Call, Batch) (Admission, error)
	Submit(context.Context, apix.Call, Batch, [][]byte) (Status, error)
}

// UploadUnit shares validation with the full sync surface. The session log
// itself owns the receipt, so this path never claims a sync_http_jobs row.
func UploadUnit(p Ports, intake UploadIntake) (apix.Unit, error) {
	if intake == nil || p.Store == nil || p.Clock == nil || len(p.Secret) == 0 {
		return apix.Unit{}, errors.New("incomplete sync upload configuration")
	}
	u := UploadDeclaration()
	u.Routes[0].Handle = apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) {
			return p.receive(ctx, c, in, false, intake), nil
		}, func(o output) output { return o })
	return u, nil
}

// UploadDeclaration is inert. Mounting requires explicit write selection.
func UploadDeclaration() apix.Unit {
	return apix.Unit{Name: UploadName, Reasons: []apix.Reason{"sync_response"},
		Routes: []apix.Route{{Method: "POST", Pattern: local, Policy: routePolicy("POST", local)}}}
}

func submitUpload(ctx context.Context, c apix.Call, b Batch, files []clip, intake UploadIntake, repair bool) output {
	if repair || b.EndID != "" || len(b.Headers["X-Omi-Wal-Coverage-Recovery"]) != 0 {
		return workerError(ErrUnavailable)
	}
	if !withinBounds(files) {
		return workerError(ErrUnavailable)
	}
	raw := make([][]byte, len(files))
	for i, f := range files {
		// The recovery clock requires separate source isolation. Never
		// silently reinterpret it as an ordinary session timestamp.
		if strings.Contains(f.Name, "_clke") || f.Timestamp < 1704067200 || f.Timestamp > float64(b.Received.UnixMicro())/1e6 {
			return workerError(ErrUnavailable)
		}
		raw[i] = f.data
	}
	a, err := intake.Preflight(ctx, c, b)
	if err != nil {
		return workerError(err)
	}
	if o := policyResult(a, &b); o.Status != 0 {
		return o
	}
	s, err := intake.Submit(ctx, c, b, raw)
	if err != nil {
		return workerError(err)
	}
	if c.Err() != nil || !SessionHandle(s.JobID) || s.Segments < 1 || s.Files != len(files) || s.Poll == nil || s.State == "" {
		return workerError(ErrUnavailable)
	}
	return start(s, false)
}
