package memorystore

import (
	"encoding/json"
	"errors"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func pendingReview(row fields) bool {
	return row["authority"] == "canonical_memory" && (row["status"] == "pending" || row["status"] == "pending_review")
}

func queueSources(tx docstore.TenantReadTx, rows []docstore.ScanRow) (map[string]docstore.Snapshot, error) {
	var ids []string
	for _, r := range rows {
		if id := reviewID(r.Fields["fact_id"]); pendingReview(r.Fields) && validDocumentID(id) {
			ids = append(ids, id)
		}
	}
	snapshots, err := tx.GetMany("memory_items", ids)
	if err != nil {
		return nil, err
	}
	byID := make(map[string]docstore.Snapshot, len(ids))
	for i, id := range ids {
		byID[id] = snapshots[i]
	}
	return byID, nil
}

func queueReason(owner, id string, item fields, src docstore.Snapshot) string {
	if !pendingReview(item) {
		return "closed"
	}
	if !validDocumentID(id) {
		return "identity_missing"
	}
	return sourceMismatch(owner, id, item, src.Fields, src.Exists)
}

// Keep both the candidate and its authoritative source behind the conversation deletion fence.
func reviewLinks(row fields) []string {
	var ids []string
	add := func(v any) {
		if id, ok := v.(string); ok && id != "" {
			ids = append(ids, id)
		}
	}
	for _, item := range []fields{row, row.object("candidate")} {
		add(item["source_conversation_id"])
		evidenceLinks(item, add)
		for _, key := range []string{"evidence", "evidence_set"} {
			entries := item[key]
			if obj := item.object(key); obj != nil {
				evidenceLinks(obj, add)
				entries = obj["references"]
			}
			eachReviewObject(entries, func(e fields) { evidenceLinks(e, add) })
		}
	}
	if linked, ok := row["memories_id"].([]any); ok {
		for _, v := range linked {
			add(v)
		}
	}
	eachReviewObject(row["memories"], func(m fields) { add(m["id"]) })
	eachReviewObject(row["provenance"], func(p fields) {
		if p["kind"] == "conversation" {
			add(p["id"])
		}
	})
	blockLinks(row, add)
	return ids
}

func eachReviewObject(v any, fn func(fields)) {
	items, ok := v.([]any)
	if !ok {
		return
	}
	for _, item := range items {
		if obj, ok := item.(map[string]any); ok {
			fn(obj)
		}
	}
}

func evidenceLinks(e fields, add func(any)) {
	add(e["conversation_id"])
	if e["source_type"] == "conversation" {
		add(e["source_id"])
	}
}

func blockLinks(row fields, add func(any)) {
	meta := row.object("metadata")
	if raw, ok := row["metadata"].(string); ok {
		if err := json.Unmarshal([]byte(raw), &meta); err != nil {
			meta = nil
		}
	}
	for _, container := range []fields{row, meta} {
		eachReviewObject(container["content_blocks"], func(b fields) {
			switch b["type"] {
			case "itemLink":
				if b["kind"] == "conversation" {
					add(b["id"])
				}
			case "captureLink", "conversationLink":
				add(b["conversation_id"])
			}
		})
	}
}

type markerReader interface {
	ScanChildren([]string, docstore.GroupScan) ([]docstore.ScanRow, error)
	GetMasked(string, []string, []string) ([]docstore.Snapshot, error)
}

// An empty collection proves absence for the page. Otherwise GetMasked
// groups up to 30 IDs per query in the same fenced snapshot.
func (w *reviewWalk) deletedLinks(tx markerReader, ids []string) (docstore.DeletedSet, error) {
	const collection = "deleted_conversations"
	ids = slices.DeleteFunc(ids, func(id string) bool { return !docstore.StorableID(id) })
	slices.Sort(ids)
	ids = slices.Compact(ids)
	if len(ids) == 0 {
		return docstore.DeletedSet{}, nil
	}
	mask := []string{"id"}
	if len(ids) > 1 {
		if w.markerReadsLeft < 1 {
			return nil, docstore.ErrDeletionsUnread
		}
		w.markerReadsLeft--
		probe, err := tx.ScanChildren(nil, docstore.GroupScan{Collection: collection, Fields: mask, Limit: 1})
		if err != nil {
			return nil, errors.Join(docstore.ErrDeletionsUnread, err)
		}
		if len(probe) == 0 {
			return docstore.DeletedSet{}, nil
		}
	}
	if len(ids) > w.markerReadsLeft {
		return nil, docstore.ErrDeletionsUnread
	}
	w.markerReadsLeft -= len(ids)
	markers, err := tx.GetMasked(collection, ids, mask)
	if err != nil {
		return nil, errors.Join(docstore.ErrDeletionsUnread, err)
	}
	removed := make(docstore.DeletedSet)
	for i, marker := range markers {
		if marker.Exists {
			removed[ids[i]] = true
		}
	}
	return removed, nil
}
