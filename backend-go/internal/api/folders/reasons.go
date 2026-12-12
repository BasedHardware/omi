package folders

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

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

// The reasons this unit emits besides the shell's own. A reason is the closed label of a
// response for metrics and logs; it is never on the wire.
const (
	ReasonFolderNotFound       apix.Reason = "folder_not_found"
	ReasonTargetNotFound       apix.Reason = "target_folder_not_found"
	ReasonConversationNotFound apix.Reason = "conversation_not_found"
	ReasonConversationLocked   apix.Reason = "conversation_locked"
	ReasonFolderLimit          apix.Reason = "folder_limit"
	ReasonSystemFolder         apix.Reason = "system_folder"
	ReasonDeleteIntoItself     apix.Reason = "delete_into_itself"
	ReasonUnknownFolders       apix.Reason = "unknown_folders"
	ReasonFolderMalformed      apix.Reason = "folder_malformed"
	ReasonFolderOverflow       apix.Reason = "folder_overflow"
	ReasonDeleteUnfinished     apix.Reason = "delete_unfinished"
	ReasonViewsUnported        apix.Reason = "views_unported"
)

// Reasons lists every reason the unit declares, each once.
func Reasons() []apix.Reason {
	return []apix.Reason{ReasonFolderNotFound, ReasonTargetNotFound, ReasonConversationNotFound,
		ReasonConversationLocked, ReasonFolderLimit, ReasonSystemFolder, ReasonDeleteIntoItself,
		ReasonUnknownFolders, ReasonFolderMalformed, ReasonFolderOverflow, ReasonDeleteUnfinished,
		ReasonViewsUnported}
}

const internalDetail = "Internal Server Error"

func refusal(status int, reason apix.Reason, detail any) *apix.Error {
	return &apix.Error{Status: status, Reason: reason, Detail: detail}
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
		reason apix.Reason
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
