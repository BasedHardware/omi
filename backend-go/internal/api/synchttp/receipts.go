package synchttp

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ReceiptsWaitName is the focused unit that serves only POST /v2/sync-local-files/receipts/wait.
const ReceiptsWaitName = "synchttp-receipts-wait"

// ReceiptsWaitUnit serves the receipt long poll alone. It reads job status through
// Processor.Lookup and the sync_http_jobs receipts through Store.Load, rechecks deletion
// through Store.Check and writes only the per-account poll counter through Cache.Poll.
// Gate decides receipt_long_poll per account; there is no process-wide switch.
func ReceiptsWaitUnit(p Ports) (apix.Unit, error) {
	if p.Store == nil || p.Cache == nil || p.Processor == nil || p.Receipts == nil || p.Gate == nil {
		return apix.Unit{}, errors.New("incomplete receipts wait configuration")
	}
	p.ReceiptWait = true
	return receiptsWait(p), nil
}

// ReceiptsWaitDeclaration declares the route without dependencies or handlers.
func ReceiptsWaitDeclaration() apix.Unit {
	u := receiptsWait(Ports{})
	u.Routes[0].Handle = nil
	return u
}

func receiptsWait(p Ports) apix.Unit {
	handle := apix.Typed(func(in apix.Input) (apix.Input, *apix.Error) { return in, nil },
		func(ctx context.Context, c apix.Call, in apix.Input) (output, error) { return p.wait(ctx, c, in), nil },
		func(o output) output { return o })
	return apix.Unit{Name: ReceiptsWaitName, Reasons: []apix.Reason{"sync_response"},
		Routes: []apix.Route{{Method: "POST", Pattern: wait, Policy: routePolicy("POST", wait), Handle: handle}}}
}
