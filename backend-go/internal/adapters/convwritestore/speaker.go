package convwritestore

import (
	"crypto/rand"
	"encoding/json"
	"fmt"
	"maps"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/convwrite"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func randomID() string {
	var b [16]byte
	rand.Read(b[:])
	b[6] = b[6]&15 | 64
	b[8] = b[8]&63 | 128
	return fmt.Sprintf("%x", b)
}

// UUIDv5 with the URL namespace, as used by legacy_conversation_segment_id.
func legacy(id string, i int) string {
	return uuid.NewSHA1(uuid.NameSpaceURL, []byte(fmt.Sprintf("omi/conversations/%s/transcript-segments/%d", id, i))).String()
}

func isAssignment(action string) bool {
	return action == "segment" || action == "speaker" || action == "bulk"
}

func (s Store) bridge(tx *docstore.Tx, e *edit, d record) (record, error) {
	seen := map[string]bool{}
	for d.data["deleted"] == true && str(d.data["sync_merged_into"]) != "" {
		if seen[e.ID] || len(seen) >= 16 {
			return d, missing()
		}
		if len(seen) == 0 {
			if err := s.donor(e, d); err != nil {
				return d, err
			}
		}
		seen[e.ID] = true
		e.ID = str(d.data["sync_merged_into"])
		next, err := read(tx, e.uid, e.ID)
		if err != nil {
			return d, err
		}
		d = next
	}
	return d, nil
}

func (e *edit) targets(segments []row, completed bool) ([]int, error) {
	byID := map[string]int{}
	for i, v := range segments {
		if id := str(v["id"]); id != "" {
			byID[id] = i
		}
	}
	var indices []int
	var unknown []string
	seen := map[int]bool{}
	for _, id := range e.IDs {
		i, ok := byID[id]
		if !ok && completed && strings.HasPrefix(id, "#index:") {
			n := strings.TrimPrefix(id, "#index:")
			parsed, err := strconv.Atoi(n)
			if err == nil && strings.Trim(n, "0123456789") == "" && parsed < len(segments) {
				i = parsed
				ok = true
			}
		}
		if !ok {
			unknown = append(unknown, id)
			continue
		}
		if !seen[i] {
			indices = append(indices, i)
			seen[i] = true
		}
	}
	if len(unknown) > 0 {
		return nil, convwrite.Refuse(409, "Unable to resolve transcript segment assignment target(s): "+strings.Join(unknown, ", "))
	}
	return indices, nil
}

func (e *edit) selectIndices(segments []row, completed bool) ([]int, error) {
	var indices []int
	switch {
	case e.Index != nil:
		if *e.Index >= 0 && *e.Index < len(segments) {
			indices = append(indices, *e.Index)
		}
	case e.Speaker != nil && len(e.IDs) == 0:
		for i, v := range segments {
			if number(v["speaker_id"]) == float64(*e.Speaker) {
				indices = append(indices, i)
			}
		}
	default:
		var err error
		indices, err = e.targets(segments, completed)
		if err != nil {
			return nil, err
		}
	}
	return e.filter(segments, indices)
}

func (e *edit) filter(segments []row, indices []int) ([]int, error) {
	if b := e.Range; b != nil && (!(b[0] >= 0 && b[1] > b[0]) || math.IsInf(b[1], 0)) {
		return nil, convwrite.Refuse(409, "Speaker assignment range must be finite with 0 <= start < end")
	}
	var out []int
	for _, i := range indices {
		v := segments[i]
		if e.Speaker != nil && number(v["speaker_id"]) != float64(*e.Speaker) {
			return nil, convwrite.Refuse(409, "Selected segments do not belong to the requested speaker")
		}
		if b := e.Range; b != nil {
			start := number(v["start"])
			if start < b[0] || start >= b[1] || number(v["end"]) > b[1] {
				continue
			}
		}
		out = append(out, i)
	}
	if len(out) == 0 {
		return nil, convwrite.Refuse(404, "Segment not found")
	}
	return out, nil
}

func (e *edit) rejection() string {
	if e.Kind == "not_a_person" {
		return e.Kind
	}
	if e.Kind == "is_user" && e.Value != "1" && !strings.EqualFold(e.Value, "true") {
		return "not_me"
	}
	return ""
}

func (e *edit) identity(receipt row) row {
	generation := int64(number(receipt["generation"])) + 1
	receipt["generation"] = generation
	rejection := e.rejection()
	id := row{"generation": generation, "decided_at": e.now.Format(time.RFC3339Nano), "person_id": nil, "is_user": e.Kind == "is_user" && rejection == ""}
	if e.Kind == "person_id" && e.Value != "" {
		id["person_id"] = e.Value
	}
	if rejection != "" {
		id["rejection"] = row{"kind": rejection, "person_id": nil}
		e.Train = false
	}
	if !e.Train {
		id["use_for_speech_training"] = false
	}
	return id
}

func applyLabel(v, id row) {
	if id["segment_only"] == true && obj(id["rejection"])["kind"] == "not_me" && v["is_user"] != true && str(v["person_id"]) != "" {
		return
	}
	v["person_id"] = id["person_id"]
	v["is_user"] = id["is_user"]
	v["speaker_match_source"] = nil
	v["speaker_label_source"] = "manual"
	switch {
	case id["is_user"] == true:
		v["speaker_identity_status"] = "user"
	case id["person_id"] != nil:
		v["speaker_identity_status"] = "not_user"
	default:
		v["speaker_identity_status"] = "unknown"
		v["speaker_label_source"] = nil
	}
}

func (e *edit) decide(segments []row, indices []int, receipt row) {
	id := e.identity(receipt)
	all := e.Speaker != nil && len(e.IDs) == 0 && e.Range == nil
	overrides := object(receipt, "segments")
	scope := segments[indices[0]]["speaker_id_scope"]
	selected := map[int]bool{}
	rejected := map[float64]any{}
	for _, i := range indices {
		v := segments[i]
		selected[i] = true
		if v["speaker_id_scope"] != scope {
			scope = nil
		}
		if all {
			delete(overrides, str(v["id"]))
			continue
		}
		entry := maps.Clone(id)
		entry["speaker_id"] = v["speaker_id"]
		if v["speaker_id_scope"] != nil {
			entry["speaker_id_scope"] = v["speaker_id_scope"]
		}
		if e.Range != nil {
			entry["segment_only"] = true
		} else if id["rejection"] != nil {
			rejected[number(v["speaker_id"])] = v["speaker_id_scope"]
		}
		overrides[str(v["id"])] = entry
	}
	if all {
		if scope != nil {
			id["speaker_id_scope"] = scope
		}
		object(receipt, "speakers")[strconv.Itoa(*e.Speaker)] = id
	}
	if len(overrides) == 0 {
		delete(receipt, "segments")
	}
	if e.Range != nil {
		id["segment_only"] = true
	}
	e.label(segments, selected, rejected, id)
}

func (s Store) assign(e *edit, m row) error {
	segments, err := s.segments(e.uid, m)
	if err != nil {
		return err
	}
	for i, v := range segments {
		if str(v["id"]) == "" {
			v["id"] = legacy(e.ID, i)
		}
		if v["speaker_id"] == nil {
			_, suffix, _ := strings.Cut(str(v["speaker"]), "_")
			n, parseErr := strconv.Atoi(suffix)
			if parseErr != nil {
				n = 0
			}
			v["speaker_id"] = n
		}
	}
	indices, err := e.selectIndices(segments, m["status"] == "completed")
	if err != nil {
		return err
	}
	receipt, err := s.receipt(e.uid, m)
	if err != nil {
		return err
	}
	e.decide(segments, indices, receipt)
	if err = s.saveLabels(e, m, segments, receipt); err != nil {
		return err
	}
	delete(m, "client_processing")
	e.patch["client_processing"] = docstore.DeleteField
	snap, err := s.snapshot(e.uid, e.ID, m)
	if err != nil {
		return err
	}
	snap["client_processing"] = nil
	e.result.Body = snap
	return nil
}

func (s Store) saveLabels(e *edit, m row, segments []row, receipt row) error {
	for k, v := range (row{"transcript_segments": segments, "manual_speaker_assignments": receipt}) {
		if m[k+"_compressed"] == true || m["data_protection_level"] == "enhanced" || str(m[k]) != "" {
			raw, err := json.Marshal(v)
			if err != nil {
				return err
			}
			value, err := s.Codec.ProtectJSON(e.uid, raw, m["data_protection_level"] == "enhanced" || str(m[k]) != "")
			if err != nil {
				return err
			}
			e.patch[k] = value
			e.patch[k+"_compressed"] = true
		} else {
			e.patch[k] = v
		}
	}
	m["transcript_segments"] = segments
	m["manual_speaker_assignments"] = receipt
	return nil
}

func (s Store) donor(e *edit, d record) error {
	segments, err := s.segments(e.uid, d.data)
	if err != nil {
		return err
	}
	if len(e.IDs) > 0 && e.rejection() == "" {
		e.Speaker = nil
	}
	indices, err := e.selectIndices(segments, false)
	if err != nil {
		return err
	}
	e.IDs = nil
	for _, i := range indices {
		if id := str(segments[i]["id"]); id != "" {
			e.IDs = append(e.IDs, id)
		}
	}
	e.Index = nil
	e.Speaker = nil
	e.Range = nil
	return nil
}

func (e *edit) label(segments []row, selected map[int]bool, rejected map[float64]any, id row) {
	for i, v := range segments {
		sc, negative := rejected[number(v["speaker_id"])]
		if selected[i] || negative && (sc == nil || sc == v["speaker_id_scope"]) {
			applyLabel(v, id)
			e.resolved = append(e.resolved, str(v["id"]))
		}
	}
}
