package main

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchconv"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/batchobjects"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Never use error text, remote codes or identifiers as metric labels.
func sessionFailureCause(err error) string {
	switch {
	case errors.Is(err, batchobjects.ErrStagingList):
		return "staging_list"
	case errors.Is(err, batchobjects.ErrStagingDelete):
		return "staging_delete"
	case errors.Is(err, batchobjects.ErrStagingChunk):
		return "invalid_staging_key"
	case errors.Is(err, docstore.ErrOwnerMismatch):
		return "owner_mismatch"
	case errors.Is(err, session.ErrInvalid):
		return "invalid_session"
	case errors.Is(err, session.ErrDeleted):
		return "deleted"
	case errors.Is(err, session.ErrRetained):
		return "retained"
	case errors.Is(err, session.ErrInitializeRefused):
		return "first_publish_refused"
	case errors.Is(err, session.ErrMissingBinding):
		return "conversation_unconfirmed"
	case errors.Is(err, docstore.ErrFieldSize):
		return "size"
	}
	if _, size := errors.AsType[*docstore.DocumentSizeError](err); size {
		return "size"
	}
	_, cause := classifyProbe(err)
	return string(cause)
}

// Keep the existing size alert and distinguish both typed Firestore limits
// without inspecting the service message (which can name a document).
func publicationSizeLimit(err error) string {
	if errors.Is(err, batchconv.ErrPartsPreparation) {
		return "multipart_prepare"
	}
	if errors.Is(err, batchconv.ErrPartsBudget) {
		return "multipart_budget"
	}
	if errors.Is(err, docstore.ErrFieldSize) {
		return "field_1048487"
	}
	if _, ok := errors.AsType[*docstore.DocumentSizeError](err); ok {
		return "document_1048576"
	}
	return ""
}
