package actionitems

import "github.com/BasedHardware/omi/backend-go/internal/platform/apix"

// The unit's reasons: why a request ended as it did, on the request metric and the log
// line. None is ever on the wire.
const (
	ReasonItemNotFound         apix.Reason = "item_not_found"
	ReasonItemLocked           apix.Reason = "item_locked"
	ReasonItemsLocked          apix.Reason = "items_locked"
	ReasonRowMalformed         apix.Reason = "stored_row_malformed"
	ReasonConversationNotFound apix.Reason = "conversation_not_found"
	ReasonConversationLocked   apix.Reason = "conversation_locked"
	ReasonSourceUnavailable    apix.Reason = "source_unavailable"
	ReasonContention           apix.Reason = "contention"
	ReasonLinkConflict         apix.Reason = "link_conflict"
	ReasonLinksUnavailable     apix.Reason = "links_unavailable"
	ReasonInvalidRange         apix.Reason = "invalid_range"
	ReasonStaleClient          apix.Reason = "stale_client_refused"
	ReasonHotClient            apix.Reason = "hot_client_throttled"
	ReasonShareNotFound        apix.Reason = "share_not_found"
	ReasonShareOwn             apix.Reason = "share_own"
	ReasonShareGone            apix.Reason = "share_gone"
	ReasonShareLocked          apix.Reason = "share_locked"
	ReasonShareAccepted        apix.Reason = "share_already_accepted"
	ReasonShareUnavailable     apix.Reason = "share_unavailable"
	ReasonShareReadUnavailable apix.Reason = "share_read_unavailable"
	ReasonShareNotCreated      apix.Reason = "share_not_created"
)

// Reasons lists every reason the unit can emit, each once.
func Reasons() []apix.Reason {
	return []apix.Reason{
		ReasonItemNotFound, ReasonItemLocked, ReasonItemsLocked, ReasonRowMalformed, ReasonConversationNotFound,
		ReasonConversationLocked, ReasonSourceUnavailable, ReasonContention, ReasonLinkConflict,
		ReasonLinksUnavailable, ReasonInvalidRange, ReasonStaleClient, ReasonHotClient, ReasonShareNotFound,
		ReasonShareOwn, ReasonShareGone, ReasonShareLocked, ReasonShareAccepted, ReasonShareUnavailable,
		ReasonShareReadUnavailable, ReasonShareNotCreated,
	}
}

// The responses the unit gives for the cases it knows. Each detail is Python's, byte for
// byte; the line is where backend/routers/action_items.py raises it.
func errItemNotFound() *apix.Error { // :185-188
	return &apix.Error{Status: 404, Reason: ReasonItemNotFound, Detail: "Action item not found"}
}

func errItemLocked() *apix.Error { // :189-190
	return &apix.Error{Status: 402, Reason: ReasonItemLocked, Detail: "A paid plan is required to access this action item."}
}

func errItemsLocked() *apix.Error { // :941
	return &apix.Error{Status: 402, Reason: ReasonItemsLocked, Detail: "A paid plan is required to delete locked action items."}
}

func errRowMalformed() *apix.Error {
	return &apix.Error{Status: 500, Reason: ReasonRowMalformed, Detail: "Internal Server Error"}
}

func errConversationNotFound() *apix.Error { // :965-966
	return &apix.Error{Status: 404, Reason: ReasonConversationNotFound, Detail: "Conversation not found"}
}

func errConversationLocked() *apix.Error { // :967-968
	return &apix.Error{Status: 402, Reason: ReasonConversationLocked, Detail: "A paid plan is required to access this conversation."}
}

func errSourceUnavailable() *apix.Error { // :396-397
	return &apix.Error{Status: 404, Reason: ReasonSourceUnavailable, Detail: "Task source conversation is unavailable."}
}

func errContention() *apix.Error { // :398-399
	return &apix.Error{
		Status: 503, Reason: ReasonContention, Detail: "Service temporarily unavailable",
		Header: map[string]string{"Retry-After": "1"},
	}
}

func errLinkConflict(message string) *apix.Error { // :390-391
	return &apix.Error{Status: 409, Reason: ReasonLinkConflict, Detail: message}
}

func errLinksUnavailable() *apix.Error {
	return &apix.Error{
		Status: 503, Reason: ReasonLinksUnavailable, Detail: "Service temporarily unavailable",
		Header: map[string]string{"Retry-After": "5"},
	}
}

func errInvalidRange(first, second string) *apix.Error { // :606-613
	return &apix.Error{Status: 400, Reason: ReasonInvalidRange, Detail: first + " must be earlier than or equal to " + second}
}

// errOwnerDeleting answers a write whose own transaction found the owner's deletion marker,
// in the form the shell's gate uses for the same state (backend/utils/other/endpoints.py:126-133).
func errOwnerDeleting() *apix.Error {
	return &apix.Error{
		Status: 403, Reason: apix.ReasonAccountDeleting,
		Detail: map[string]any{"code": "account_deletion_in_progress", "retryable": false},
	}
}

func errShareNotFound() *apix.Error { // :1127, :1156
	return &apix.Error{Status: 404, Reason: ReasonShareNotFound, Detail: "Share link expired or not found"}
}

func errShareUnavailable() *apix.Error { // :1180-1181
	return &apix.Error{Status: 503, Reason: ReasonShareUnavailable, Detail: "Service temporarily unavailable"}
}

func errShareReadUnavailable() *apix.Error {
	return &apix.Error{
		Status: 503, Reason: ReasonShareReadUnavailable, Detail: "Service temporarily unavailable",
		Header: map[string]string{"Retry-After": "60"},
	}
}
