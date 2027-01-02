package syncreceipts

import (
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Admission projects workerd's committed upload onto the Python start_response
// wire. The last part of an external manifest returns all its chunks. An empty
// receipt is only staged, even though workerd already knows its eventual ID.
func Admission(c apix.Call, details session.UploadDetails, receipt session.UploadReceipt) (synchttp.AdmissionReceipt, error) {
	if c.Err() != nil || !SessionHandle(receipt.Handle) || details.ContentID == "" || details.EngineEpoch <= 0 ||
		len(receipt.Chunks) == 0 || len(details.Keys) == 0 || receipt.Handle != session.UploadHandle(details.Keys) {
		return synchttp.AdmissionReceipt{}, synchttp.ErrUnavailable
	}
	pending := make(map[session.IdempotencyKey]bool, len(details.Keys))
	for _, key := range details.Keys {
		pending[key] = true
	}
	for _, chunk := range receipt.Chunks {
		if chunk.UID != c.Tenant() || !pending[chunk.Key] {
			return synchttp.AdmissionReceipt{}, synchttp.ErrUnavailable
		}
		delete(pending, chunk.Key)
	}
	if len(pending) != 0 {
		return synchttp.AdmissionReceipt{}, synchttp.ErrUnavailable
	}
	return synchttp.AdmissionReceipt{ContentID: details.ContentID, Status: synchttp.Status{
		JobID: receipt.Handle, State: "queued", Files: details.Files, Segments: len(receipt.Chunks), Lane: details.Lane, Poll: new(3000),
	}}, nil
}
