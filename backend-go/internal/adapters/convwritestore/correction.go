package convwritestore

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func conflict() *apix.Error {
	return convwrite.Refuse(409, "Transcript changed; refresh before retrying")
}

func (s Store) correct(tx *docstore.Tx, e *edit, m row) error {
	if str(m["transcript_corrections_moved_to"]) != "" {
		return conflict()
	}
	segments, err := s.segments(e.uid, m)
	if err != nil {
		return err
	}
	path, err := docstore.Doc("users", e.uid, "transcript_corrections", e.ID)
	if err != nil {
		return err
	}
	var source row
	exists, err := tx.Get(path, &source)
	if err != nil {
		return err
	}
	var entries []row
	if exists {
		entries, err = s.entries(e.uid, source)
		if err != nil {
			return err
		}
	} else if m["has_transcript_corrections"] == true {
		return conflict()
	}
	original := slices.Clone(segments)
	if err = applyEntries(segments, entries); err != nil {
		return err
	}
	for i, v := range segments {
		id := str(v["id"])
		if id == "" {
			id = legacy(e.ID, i)
		}
		if id != e.SegmentID {
			continue
		}
		e.Text = strings.TrimSpace(e.Text)
		if v["text"] == e.Text {
			return nil
		}
		return s.writeCorrection(tx, e, m, original[i], path, entries, e.change(i, v, linePlaces(segments), entries))
	}
	return convwrite.Refuse(404, "Segment not found")
}

func (e *edit) change(i int, v row, places map[string]int, entries []row) row {
	deps := []string{}
	for _, entry := range entries {
		if at, _ := lineIndex(places, entry); entry["undone"] != true && at == i {
			deps = append(deps, str(entry["change_id"]))
		}
	}
	slices.Sort(deps)
	id := randomID()
	return row{"segment_id": e.SegmentID, "legacy_anchor": str(v["id"]) == "", "conversation_id": e.ID, "segment_index": i,
		"start": v["start"], "before": v["text"], "after": e.Text, "kind": "transcript", "source": "user", "change_id": fmt.Sprintf("%s-%s-%s-%s-%s", id[:8], id[8:12], id[12:16], id[16:20], id[20:]),
		"created_at": reviewTime(e.now), "undone": false, "depends_on": slices.Compact(deps)}
}

func reviewTime(t time.Time) row { return row{"__review_datetime__": t.UTC().Format(time.RFC3339Nano)} }
func (e *edit) invalidate(m row) {
	e.patch["client_processing"] = docstore.DeleteField
	e.patch["updated_at"] = e.now
	e.patch["has_user_transcript_corrections"] = true
	structured := obj(m["structured"])
	for _, field := range []string{"sections", "action_items"} {
		items := slices.Clone(list(structured[field]))
		for i, v := range items {
			if slices.Contains(list(obj(v)["source_segment_ids"]), any(e.SegmentID)) {
				copyItem := maps.Clone(obj(v))
				copyItem["source_segment_ids"] = []string{}
				items[i] = copyItem
				e.patch["structured."+field] = items
			}
		}
	}
	claims := list(structured["note_claims"])
	kept := slices.DeleteFunc(slices.Clone(claims), func(v any) bool {
		speech := "speech:" + e.SegmentID
		if slices.Contains(list(obj(v)["evidence_ids"]), any(speech)) {
			return true
		}
		for _, source := range list(obj(v)["evidence_sources"]) {
			item := obj(source)
			if item["source_kind"] == "speech" && (item["source_ref"] == e.SegmentID || item["id"] == speech) {
				return true
			}
		}
		return false
	})
	if len(kept) != len(claims) {
		e.patch["structured.note_claims"] = kept
	}
}

func state(v any, exists bool) row {
	if !exists {
		return row{"present": false}
	}
	if t, ok := v.(time.Time); ok {
		v = reviewTime(t)
	}
	return row{"present": true, "value": v}
}

func (s Store) journal(e *edit, m, anchor, change row) (row, error) {
	before, after := row{}, row{}
	for k, v := range e.patch {
		parent, key := m, k
		if sub, field, nested := strings.Cut(k, "."); nested {
			parent = obj(m[sub])
			key = field
		}
		old, ok := parent[key]
		before[k] = state(old, ok)
		after[k] = state(v, k != "client_processing")
	}
	raw, err := json.Marshal([]row{{"id": anchor["id"], "start": anchor["start"], "end": anchor["end"], "text": anchor["text"]}})
	if err != nil {
		return nil, err
	}
	receipt := row{"conversation_id": e.ID, "original_anchor_indices": []any{change["segment_index"]}, "original_fingerprint": fmt.Sprintf("%x", sha256.Sum256(raw)), "corrections": []row{change}, "before": before, "after": after}
	id := str(change["change_id"])
	meta := row{"change_id": id, "kind": "other", "edit_kind": "transcript", "title": "Edit transcript", "before": clip(str(change["before"])), "after": clip(e.Text), "created_at": change["created_at"], "undone": false, "refs": []row{{"type": "conversation", "id": e.ID, "label": obj(m["structured"])["title"]}}}
	journal := row{"created_at": e.now, "edit_key": "user:transcript:" + id}
	for k, value := range map[string]row{"change": meta, "transcript_overlay": receipt} {
		b, marshalErr := json.Marshal(value)
		if marshalErr != nil {
			return nil, marshalErr
		}
		encrypted, sealErr := s.Codec.Seal(e.uid, b)
		if sealErr != nil {
			return nil, sealErr
		}
		journal[k] = row{"review_encrypted_v1": encrypted}
	}
	return journal, nil
}

func clip(s string) string { r := []rune(s); return string(r[:min(len(r), 4000)]) }

func (s Store) writeCorrection(tx *docstore.Tx, e *edit, m, anchor row, path docstore.Ref, entries []row, change row) error {
	e.invalidate(m)
	journal, err := s.journal(e, m, anchor, change)
	if err != nil {
		return err
	}
	raw, err := json.Marshal(append(entries, change))
	if err != nil {
		return err
	}
	if len(raw) > 700000 {
		return convwrite.Refuse(409, "Transcript correction history is full")
	}
	encrypted, err := s.Codec.Seal(e.uid, raw)
	if err != nil {
		return err
	}
	overlay := row{"source": row{"review_encrypted_v1": encrypted}}
	e.patch["transcript_correction_overlay"] = overlay
	e.patch["has_transcript_corrections"] = true
	if err = tx.Set(path, overlay); err != nil {
		return err
	}
	key := fmt.Sprintf("%x", sha256.Sum256([]byte(str(change["change_id"]))))
	history, err := docstore.Doc("users", e.uid, "review_changes", key)
	if err != nil {
		return err
	}
	return tx.Create(history, journal)
}
