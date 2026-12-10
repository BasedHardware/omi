package folders

import "errors"

// The statuses the unit answers with. A family may not import net/http.
const (
	statusNoContent     = 204
	statusBadRequest    = 400
	statusPaymentNeeded = 402
	statusNotFound      = 404
	statusUnprocessable = 422
	statusInternal      = 500
	statusUnavailable   = 503
)

// Reason is the closed label of a response, for metrics and logs; it is never on the wire.
//
// CLEANUP-NOTE: becomes apix.Reason when internal/platform/apix lands.
type Reason string

// The reasons this unit emits. invalid_request is the shell's name for a refused request
// shape and is used, not redeclared, once the shell exists.
const (
	ReasonFolderNotFound       Reason = "folder_not_found"
	ReasonTargetNotFound       Reason = "target_folder_not_found"
	ReasonConversationNotFound Reason = "conversation_not_found"
	ReasonConversationLocked   Reason = "conversation_locked"
	ReasonFolderLimit          Reason = "folder_limit"
	ReasonSystemFolder         Reason = "system_folder"
	ReasonDeleteIntoItself     Reason = "delete_into_itself"
	ReasonUnknownFolders       Reason = "unknown_folders"
	ReasonFolderMalformed      Reason = "folder_malformed"
	ReasonFolderOverflow       Reason = "folder_overflow"
	ReasonDeleteUnfinished     Reason = "delete_unfinished"
	ReasonViewsUnported        Reason = "views_unported"
	ReasonInvalidRequest       Reason = "invalid_request"
)

// Reasons lists every reason the unit can emit, each once.
func Reasons() []Reason {
	return []Reason{ReasonFolderNotFound, ReasonTargetNotFound, ReasonConversationNotFound,
		ReasonConversationLocked, ReasonFolderLimit, ReasonSystemFolder, ReasonDeleteIntoItself,
		ReasonUnknownFolders, ReasonFolderMalformed, ReasonFolderOverflow, ReasonDeleteUnfinished,
		ReasonViewsUnported, ReasonInvalidRequest}
}

// ResponseError is a refusal the unit knows: the status and detail Python sends for the
// case, and its reason. Detail is marshalled as {"detail": Detail}.
//
// CLEANUP-NOTE: becomes *apix.Error when internal/platform/apix lands.
type ResponseError struct {
	Status int
	Reason Reason
	Detail any
}

func (e *ResponseError) Error() string { return "folders: " + string(e.Reason) }

const internalDetail = "Internal Server Error"

func refusal(status int, reason Reason, detail any) *ResponseError {
	return &ResponseError{Status: status, Reason: reason, Detail: detail}
}

// refused turns a port's refusal into the response Python sends for it. Any other error is
// returned unchanged for the shell to map (an owner being deleted, a store fault).
func refused(err error) error {
	var conversation *ConversationNotFoundError
	var unknown *UnknownFoldersError
	switch {
	case err == nil:
		return nil
	case errors.As(err, &conversation):
		detail := "Conversation not found"
		if conversation.Bulk {
			detail = "Conversation " + conversation.ID + " not found"
		}
		return refusal(statusNotFound, ReasonConversationNotFound, detail)
	case errors.As(err, &unknown):
		return refusal(statusUnprocessable, ReasonUnknownFolders,
			map[string]any{"message": "Unknown folder IDs", "folder_ids": unknown.IDs})
	}
	for _, known := range []struct {
		err    error
		status int
		reason Reason
		detail string
	}{
		{ErrFolderNotFound, statusNotFound, ReasonFolderNotFound, "Folder not found"},
		{ErrTargetNotFound, statusNotFound, ReasonTargetNotFound, "Target folder not found"},
		{ErrFolderLimit, statusBadRequest, ReasonFolderLimit, "Maximum folder limit reached (50 custom folders)"},
		{ErrSystemFolder, statusBadRequest, ReasonSystemFolder, "Cannot delete system folder"},
		{ErrDeleteIntoItself, statusBadRequest, ReasonDeleteIntoItself, "Cannot move conversations to the folder being deleted"},
		{ErrConversationLocked, statusPaymentNeeded, ReasonConversationLocked, "A paid plan is required to access this conversation."},
		{ErrMalformedFolder, statusInternal, ReasonFolderMalformed, internalDetail},
		{ErrFolderOverflow, statusInternal, ReasonFolderOverflow, internalDetail},
		{ErrViewsUnported, statusInternal, ReasonViewsUnported, internalDetail},
		{ErrDeleteUnfinished, statusUnavailable, ReasonDeleteUnfinished, "Folder delete is still in progress. Retry the request."},
	} {
		if errors.Is(err, known.err) {
			return refusal(known.status, known.reason, known.detail)
		}
	}
	return err
}
