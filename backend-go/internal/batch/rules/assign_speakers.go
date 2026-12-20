package rules

import (
	"maps"
	"slices"
	"strconv"
	"strings"
)

type assignmentVoice struct{ scope, label string }

type assignmentSpeakers struct {
	voices map[assignmentVoice]int
	people map[string]int
	owner  *int
	next   int
}

// speaker_identity.py:74-153 preserves persisted bindings, reserves 99, and
// lets only legacy sync labels reuse a known speaker identity.
func newAssignmentSpeakers(segments []AssignmentRow) *assignmentSpeakers {
	a := &assignmentSpeakers{voices: map[assignmentVoice]int{}, people: map[string]int{}}
	for _, segment := range segments {
		if !assignNumeric(segment, "speaker_id") {
			continue
		}
		id := int(assignNumber(segment, "speaker_id"))
		a.next = max(a.next, id+1)
		a.remember(segment, id)
		if key := assignVoice(segment, false); key.scope != "" && key.label != "" {
			if _, exists := a.voices[key]; !exists {
				a.voices[key] = id
			}
		}
	}
	return a
}

func (a *assignmentSpeakers) remember(segment AssignmentRow, id int) {
	if id == 99 || assignText(segment, "speaker_label_source") == "carried" {
		return
	}
	if assignTruthy(segment["is_user"]) {
		if a.owner == nil {
			a.owner = &id
		}
		return
	}
	if person := assignText(segment, "person_id"); person != "" {
		if _, exists := a.people[person]; !exists {
			a.people[person] = id
		}
	}
}

func (a *assignmentSpeakers) assign(segment AssignmentRow) {
	key := assignVoice(segment, true)
	if key.scope == "" {
		return
	}
	id, exists := a.voices[key]
	if !exists && strings.HasPrefix(key.scope, "sync:") && assignText(segment, "speaker_label_source") != "carried" {
		if assignTruthy(segment["is_user"]) && a.owner != nil {
			id, exists = *a.owner, true
		} else {
			id, exists = a.people[assignText(segment, "person_id")]
		}
	}
	if !exists {
		if a.next == 99 {
			a.next++
		}
		id = a.next
		a.next++
	}
	a.voices[key] = id
	a.remember(segment, id)
	segment["speaker_id"] = id
}

func assignVoice(segment AssignmentRow, fallback bool) assignmentVoice {
	label := assignText(segment, "speaker")
	if label == "" && fallback {
		label = "SPEAKER_00"
		if assignNumeric(segment, "speaker_id") {
			label = "SPEAKER_" + assignIntString(segment, "speaker_id")
		}
	}
	return assignmentVoice{assignText(segment, "speaker_id_scope"), assignCanonicalLabel(label)}
}

func assignCanonicalLabel(label string) string {
	if digits, found := strings.CutPrefix(label, "SPEAKER_"); found && digits != "" &&
		strings.Trim(digits, "0123456789") == "" {
		digits = strings.TrimLeft(digits, "0")
		if digits == "" {
			digits = "0"
		}
		return "SPEAKER_" + digits
	}
	return label
}

func assignReceiptEntries(receipt AssignmentRow, key string) AssignmentRow {
	return assignObject(receipt[key])
}

// manual_speaker_assignments.py:74-161 resolves manual decisions by
// generation, preserving Python's order for different kinds at a tie.
func assignManualDecision(segment, receipt AssignmentRow, rejected map[string]AssignmentRow) AssignmentRow {
	id := assignIntString(segment, "speaker_id")
	scope := assignText(segment, "speaker_id_scope")
	bySpeaker := assignObject(assignReceiptEntries(receipt, "speakers")[id])
	source := assignText(bySpeaker, "source")
	if source == "carried" && !assignEqual(bySpeaker["speaker_id_scope"], segment["speaker_id_scope"]) ||
		source == "recording_legacy" && scope != "" {
		bySpeaker = nil
	}
	negative := rejected[id]
	if negative["speaker_id_scope"] != nil && !assignEqual(negative["speaker_id_scope"], segment["speaker_id_scope"]) {
		negative = nil
	}
	key := assignVoice(segment, false)
	var voice AssignmentRow
	if key.label != "" && key.scope != "" {
		voiceKey := "[" + assignPythonQuote(key.scope) + "," + assignPythonQuote(key.label) + "]"
		voice = assignObject(assignReceiptEntries(receipt, "voices")[voiceKey])
	}
	var best AssignmentRow
	for _, d := range []AssignmentRow{assignObject(assignReceiptEntries(receipt, "segments")[assignText(segment, "id")]), bySpeaker, negative, voice} {
		if len(d) > 0 && (best == nil || assignNumber(d, "generation") > assignNumber(best, "generation")) {
			best = d
		}
	}
	return best
}

func assignRejected(receipt AssignmentRow) map[string]AssignmentRow {
	decisions := map[string][]AssignmentRow{}
	for key, value := range assignReceiptEntries(receipt, "speakers") {
		if id, err := strconv.Atoi(key); err == nil && assignObject(value) != nil {
			key = strconv.Itoa(id)
			decisions[key] = append(decisions[key], assignObject(value))
		}
	}
	segments := assignReceiptEntries(receipt, "segments")
	for _, key := range slices.Sorted(maps.Keys(segments)) {
		entry := assignObject(segments[key])
		if !assignTruthy(entry["segment_only"]) && assignNumeric(entry, "speaker_id") {
			id := assignIntString(entry, "speaker_id")
			decisions[id] = append(decisions[id], entry)
		}
	}
	rejected := map[string]AssignmentRow{}
	for id, entries := range decisions {
		bestPositive := -1.0
		var best AssignmentRow
		for _, entry := range entries {
			generation := assignNumber(entry, "generation")
			if !assignTruthy(entry["rejection"]) {
				bestPositive = max(bestPositive, generation)
			} else if best == nil || generation >= assignNumber(best, "generation") {
				best = entry
			}
		}
		if best != nil && bestPositive <= assignNumber(best, "generation") {
			rejected[id] = best
		}
	}
	return rejected
}

func assignApplyManual(segments []AssignmentRow, receipt AssignmentRow) []AssignmentRow {
	if len(assignReceiptEntries(receipt, "speakers")) == 0 && len(assignReceiptEntries(receipt, "segments")) == 0 &&
		len(assignReceiptEntries(receipt, "voices")) == 0 {
		return segments
	}
	result := slices.Clone(segments)
	rejected := assignRejected(receipt)
	for i, segment := range segments {
		decision := assignManualDecision(segment, receipt, rejected)
		if decision != nil {
			result[i] = assignApplyDecision(segment, decision)
		}
	}
	return result
}

func assignApplyDecision(segment, decision AssignmentRow) AssignmentRow {
	rejection := assignText(assignObject(decision["rejection"]), "kind")
	if assignTruthy(decision["segment_only"]) && rejection == "not_me" &&
		!assignTruthy(segment["is_user"]) && assignTruthy(segment["person_id"]) {
		return segment
	}
	isUser := assignTruthy(decision["is_user"])
	person := decision["person_id"]
	status := "unknown"
	var source any
	switch {
	case isUser:
		status = "user"
	case assignTruthy(person):
		status = "not_user"
	}
	if status != "unknown" {
		source = "manual"
		if assignText(decision, "source") == "carried" {
			source = "carried"
		}
	}
	if assignEqual(segment["is_user"], isUser) && assignEqual(segment["person_id"], person) &&
		segment["speaker_identity_status"] == status && segment["speaker_match_source"] == nil &&
		assignEqual(segment["speaker_label_source"], source) {
		return segment
	}
	out := maps.Clone(segment)
	out["is_user"], out["person_id"], out["speaker_identity_status"] = isUser, person, status
	out["speaker_label_source"], out["speaker_match_source"] = source, nil
	return out
}
