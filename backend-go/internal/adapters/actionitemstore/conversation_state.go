package actionitemstore

import (
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/actionitems/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

// conversationState reads whether a conversation's tasks may be listed (reading) or linked to it.
func conversationState(get tenantGet, id string, reading bool) (ConversationState, error) {
	var fields map[string]any
	found, err := get([]string{conversationsCollection, id}, &fields)
	if errors.Is(err, docstore.ErrPath) {
		return ConversationState{}, nil
	}
	if err != nil || !found {
		return ConversationState{}, err
	}
	row := rules.Fields(fields)
	visible := !rules.Truthy(row["deleted"]) && !rules.Truthy(row["recording"]) && !playback.Quarantined(fields)
	// Python answers a locked row 402 before it checks a reader's row for a withdrawal.
	visible = visible && (!reading || row.Locked() || !playback.Withdrawn(fields))
	return ConversationState{Visible: visible, Locked: visible && row.Locked()}, nil
}
