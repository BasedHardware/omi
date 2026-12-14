package syncreceipts

import (
	"context"
	"errors"
	"strings"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// ErrNoSession means the owner has no Go Batch session upload under the handle, or the
// owner's queue tenancy was erased. Both answer as an unknown job.
var ErrNoSession = errors.New("syncreceipts: no session upload")

// errReadOnly refuses the admission half of api.SyncProcessor: the receipts/wait unit never
// calls it, and this adapter never writes.
var errReadOnly = errors.New("syncreceipts: read-only lookup")

// Lookup implements the read half of api.SyncProcessor for POST
// /v2/sync-local-files/receipts/wait, matching Python's _read_sync_job_status for the
// handles Go owns (utils/sync/go_batch_status.py read_go_sync_job_status):
//
//   - bp_go_<64 hex> is a Go Batch session upload. Session reads it as workerd's
//     GET /internal/batch/session-status/{handle} does (Python go_session.status).
//   - Any other bp_ handle is not found here, so the unit reads its sync_http_jobs receipt.
//     Python's ledger view for such a handle has no writer in either tree: it answers 404
//     or 503, which the wait already maps to fallback.
//   - Legacy Python handles (Redis sync_jobs, durable batch jobs) are not found, so the wait
//     names them in fallback and the phone polls Python. Nothing here finalizes stale jobs or
//     restarts a durable poll.
type Lookup struct {
	Session func(context.Context, apix.Call, string) (api.Status, error)
}

var _ api.SyncProcessor = Lookup{}

// SessionHandle reports whether id is a Go Batch session handle (go_session.is_handle).
func SessionHandle(id string) bool {
	key, ok := strings.CutPrefix(id, "bp_go_")
	if !ok || len(key) != 64 {
		return false
	}
	for _, r := range key {
		if (r < '0' || r > '9') && (r < 'a' || r > 'f') {
			return false
		}
	}
	return true
}

// Lookup returns the session status of a Go Batch handle. A read failure, or a status for
// another handle, is api.ErrUnavailable: the wait then hands the job to the status poll.
func (l Lookup) Lookup(ctx context.Context, c apix.Call, id string, _ bool) (api.Status, bool, error) {
	if !SessionHandle(id) {
		return api.Status{}, false, nil
	}
	if l.Session == nil {
		return api.Status{}, false, api.ErrUnavailable
	}
	s, err := l.Session(ctx, c, id)
	switch {
	case errors.Is(err, ErrNoSession):
		return api.Status{}, false, nil
	case err != nil, s.JobID != id:
		return api.Status{}, false, api.ErrUnavailable
	}
	return s, true, nil
}

// RenewCustody is refused: the lookup admits nothing.
func (Lookup) RenewCustody(context.Context, apix.Call, string) error { return errReadOnly }

// Preflight is refused: the lookup admits nothing.
func (Lookup) Preflight(context.Context, apix.Call, api.Batch) (api.Admission, error) {
	return api.Admission{}, errReadOnly
}

// Admit is refused: the lookup admits nothing.
func (Lookup) Admit(context.Context, apix.Call, api.Batch) (api.Status, error) {
	return api.Status{}, errReadOnly
}

// Release is refused: the lookup releases nothing.
func (Lookup) Release(context.Context, apix.Call, string) error { return errReadOnly }
