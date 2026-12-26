package syncreceipts

import (
	"context"
	"errors"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"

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
func SessionHandle(id string) bool { return api.SessionHandle(id) }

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
func (Lookup) Admit(context.Context, apix.Call, api.Batch) (api.AdmissionReceipt, error) {
	return api.AdmissionReceipt{}, errReadOnly
}

// Release is refused: the lookup releases nothing.
func (Lookup) Release(context.Context, apix.Call, string) error { return errReadOnly }

// LegacyMissing checks the Redis job before the retired-handle collection,
// as in routers/sync.py. A live job can need finalization by Python.
func LegacyMissing(cache *redisx.Client, docs *docstore.Store, stage string) func(context.Context, apix.Call, string) bool {
	prefix, collection := "sync_job:", "sync_retired_handles"
	if stage != "prod" {
		prefix, collection = stage+":"+prefix, collection+"_"+stage
	}
	return func(ctx context.Context, c apix.Call, id string) bool {
		exists, err := cache.Do(ctx, "EXISTS", prefix+id)
		if err != nil || exists.Int != 0 {
			return false
		}
		if utf8.RuneCountInString(id) > 128 {
			return true
		}
		ref, err := docstore.Doc(collection, id)
		if err != nil {
			return false
		}
		absent := false
		err = docs.FencedRead(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
			var fields map[string]any
			found, readErr := tx.Get(ref, &fields)
			absent = !found
			return readErr
		})
		return err == nil && absent
	}
}
