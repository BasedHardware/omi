package batchconv

import (
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// verifyCorrections is the transactional overlay read in
// backend/database/sync_assignment.py:54–64. It preserves every anchor,
// including undone corrections, as in utils/agent_capabilities/transcripts.py:36–46.
func (r *Reader) verifyCorrections(id string, current, fields map[string]any) error {
	if !truthy(current["has_transcript_corrections"]) {
		return nil
	}
	ref, err := r.child("transcript_corrections", id)
	if err != nil {
		return err
	}
	overlay, err := r.read(ref, "utils.agent_capabilities.transcripts.load_entries")
	if err != nil {
		return err
	}
	entries, err := r.correctionEntries(overlay.fields["source"])
	if err != nil {
		return err
	}
	raw, err := reveal(r.codec, r.owner, current[transcriptField], truthy(current[transcriptField+"_compressed"]))
	if err != nil {
		return err
	}
	if !sameAnchors(entries, items(raw), value[[]any](fields, transcriptField)) {
		return batch.ErrProjectionConflict
	}
	return nil
}

func (r *Reader) correctionEntries(raw any) ([]any, error) {
	if envelope := value[string](asMap(raw), "review_encrypted_v1"); envelope != "" {
		plain, err := r.codec.Open(r.owner, envelope)
		if err != nil {
			return nil, err
		}
		raw, err = parseJSON(plain)
		if err != nil {
			return nil, err
		}
	}
	entries, ok := raw.([]any)
	if !ok || len(entries) > 10000 {
		return nil, crypt.ErrUnreadable
	}
	return entries, nil
}

func items(raw any) []any {
	if values, ok := raw.([]any); ok {
		return values
	}
	return nil
}

func sameAnchors(entries, before, after []any) bool {
	for _, raw := range entries {
		idx, ok := correctionIndex(asMap(raw)["segment_index"])
		if !ok || idx < 0 || idx >= int64(min(len(before), len(after))) {
			return false
		}
		a, b := asMap(before[idx]), asMap(after[idx])
		if a == nil || b == nil || !equalAnchor(a["id"], b["id"]) || !equalAnchor(a["text"], b["text"]) ||
			!equalAnchor(a["start"], b["start"]) || !equalAnchor(a["end"], b["end"]) {
			return false
		}
	}
	return true
}

func correctionIndex(raw any) (int64, bool) {
	switch idx := raw.(type) {
	case int64:
		return idx, true
	case json.Number:
		num, err := idx.Int64()
		return num, err == nil
	default:
		return 0, false
	}
}

func equalAnchor(a, b any) bool {
	switch x := a.(type) {
	case nil:
		return b == nil
	case string:
		y, ok := b.(string)
		return ok && x == y
	default:
		x, ok := correctionNumber(a)
		y, otherOK := correctionNumber(b)
		return ok && otherOK && x == y
	}
}

func correctionNumber(raw any) (float64, bool) {
	switch n := raw.(type) {
	case float64:
		return n, true
	case int64:
		return float64(n), true
	case json.Number:
		num, err := n.Float64()
		return num, err == nil
	default:
		return 0, false
	}
}
