package devapistore

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// recapSources is _summary_sources (backend/database/conversation_sources.py:123-145): every
// conversation a recap names, from the lists that carry one.
func recapSources(row developer.Document) []string {
	var ids []string
	add := func(value any) {
		if id, ok := value.(string); ok && id != "" {
			ids = append(ids, id)
		}
	}
	for _, list := range []string{"conversation_refs", "highlights", "action_items", "unresolved_questions",
		"decisions_made", "knowledge_nuggets", "locations"} {
		items, _ := row[list].([]any)
		for _, item := range items {
			fields, ok := item.(map[string]any)
			if !ok {
				continue
			}
			switch list {
			case "conversation_refs":
				add(fields["id"])
			case "highlights":
				values, _ := fields["conversation_ids"].([]any)
				for _, value := range values {
					add(value)
				}
			case "action_items":
				add(fields["source_conversation_id"])
			default:
				add(fields["conversation_id"])
			}
		}
	}
	return ids
}

// recapMarkers is deleted_ids (backend/database/conversation_markers.py:89-206) as
// visible_records calls it: which of these conversations have a deletion marker. From ten ids
// on, one empty-collection probe proves there are none, if the budget can still afford the
// ids. With a budget the markers are read by id queries of 30, else by point reads of 100.
// Every read is charged to left before it is made. An id with a slash, an overdrawn budget
// and a failed read are each ConversationMarkersUnavailable (conversation_markers.py:104-106),
// which the app answers as markersUnavailable (utils/other/account_gate_app.py:93-97).
func recapMarkers(tx docstore.TenantReadTx, ids []string, left *int) (map[string]bool, error) {
	seen := map[string]bool{}
	var keys []string
	for _, id := range ids {
		if strings.Contains(id, "/") {
			return nil, markersUnavailable()
		}
		if !seen[id] {
			seen[id] = true
			keys = append(keys, id)
		}
	}
	if len(keys) == 0 {
		return nil, nil
	}
	charge := func(n int) error {
		if left == nil {
			return nil
		}
		if *left -= n; *left < 0 {
			return markersUnavailable()
		}
		return nil
	}
	fields := []string{"deleted_at"}
	if len(keys) >= 10 && (left == nil || *left > len(keys)) {
		if err := charge(1); err != nil {
			return nil, err
		}
		rows, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: "deleted_conversations", Limit: 1, Fields: fields})
		if err != nil {
			return nil, markersUnavailable()
		}
		if len(rows) == 0 {
			return nil, nil
		}
	}
	size := 100
	if left != nil && len(keys) >= 10 {
		size = 30
	}
	deleted := map[string]bool{}
	for start := 0; start < len(keys); start += size {
		batch := keys[start:min(len(keys), start+size)]
		if err := charge(len(batch)); err != nil {
			return nil, err
		}
		var markers []docstore.Snapshot
		var err error
		if size == 30 {
			markers, err = tx.GetMasked("deleted_conversations", batch, fields)
		} else {
			markers, err = tx.GetMany("deleted_conversations", batch)
		}
		if err != nil {
			return nil, markersUnavailable()
		}
		for i, marker := range markers {
			if marker.Exists {
				deleted[batch[i]] = true
			}
		}
	}
	return deleted, nil
}

func markersUnavailable() *apix.Error {
	return &apix.Error{Status: 503, Reason: developer.ReasonUnavailable, Detail: "Conversation temporarily unavailable",
		Header: map[string]string{"Retry-After": "2"}}
}
