package convwire

import (
	"maps"
	"slices"
	"strconv"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/audiospans"
)

// ported lists every Python validator and serializer this package reproduces, as
// "Model.function". schema_gen.go names each model's hooks; one missing here is unproven.
func ported(hook string) bool {
	switch hook {
	case "AudioFile.expand_stored_spans",
		"Conversation._project_capture_coverage", // models/conversation.py
		"Conversation._project_excluded_speakers",
		"Conversation._collect_match_scores",       // writes only the excluded speaker_match_scores
		"Conversation._validate_match_scores",      // ditto; swallows every error
		"Conversation._validate_owner_diagnostics", // excluded; normalize never raises on decoded data
		"Conversation._serialize_current_note_claims",
		"Conversation._serialize_match_scores",
		"Conversation.__init__",
		"Structured.set_category_default_on_error", // models/structured.py fallback models
		"Structured.default_stored_participant_source",
		"Structured._omit_unset_rich_fields",
		"Section._omit_unset_kind",
		"Participant.fold_unreleased_sources",
		"Participant.keep_numeric_bindings",
		"TaskDue.validate_precision",                        // models/task_due.py
		"ProjectedStructure._emoji_through_shared_fallback", // models/client_processing.py
		"TranscriptSegment._serialize_internal_evidence",    // models/transcript_segment.py
		"TranscriptSegment.__init__",
		"ConversationPhoto.validate_storage_id", // models/conversation_photo.py
		"ConversationPhoto.validate_content_type",
		"ConversationSpeakers._serialize_storage_receipts": // adds nothing in JSON mode
		return true
	}
	return false
}

// skipValidation names excluded fields whose before-validator turns any input into a valid
// value, so they can neither fail the row nor reach the wire.
func skipValidation(model, field string) bool {
	return model == "Conversation" && (field == "speaker_match_scores" || field == "owner_recognition_diagnostics")
}

// beforeModel runs a model's custom __init__ preamble and its mode='before' model validators.
// It copies the map before changing it, as Python's {**data} does.
func beforeModel(name string, data map[string]any, onDamage func()) (map[string]any, error) {
	switch name {
	case "AudioFile":
		file, err := audiospans.File(data, onDamage)
		if err != nil {
			return nil, invalid("AudioFile: invalid stored spans")
		}
		return file, nil
	case "Conversation":
		withIDs, err := legacySegmentIDs(audiospans.ForDisplay(data, onDamage))
		if err != nil {
			return nil, err
		}
		return projectExcludedSpeakers(projectCaptureCoverage(withIDs))
	case "TranscriptSegment":
		if _, ok := data["speaker_identity_status"]; !ok {
			if isUser := asBool(data["is_user"]); isUser {
				return with(data, "speaker_identity_status", "user"), nil
			}
		}
	}
	return data, nil
}

func with(data map[string]any, key string, v any) map[string]any {
	out := make(map[string]any, len(data)+1)
	maps.Copy(out, data)
	out[key] = v
	return out
}

// legacySegmentIDs is Conversation.__init__'s preamble: a stored segment without an id gets
// uuid5(NAMESPACE_URL, "omi/conversations/{id}/transcript-segments/{index}").
func legacySegmentIDs(data map[string]any) (map[string]any, error) {
	segments, ok := data["transcript_segments"].([]any)
	id := data["id"]
	if !ok || !truthy(id) {
		return data, nil
	}
	conversationID, ok := id.(string)
	if !ok {
		return nil, unproven("segment ids from a non-string conversation id")
	}
	out := make([]any, len(segments))
	for i, raw := range segments {
		segment, ok := raw.(map[string]any)
		if ok && !truthy(segment["id"]) {
			raw = with(segment, "id", uuid5URL("omi/conversations/"+conversationID+"/transcript-segments/"+strconv.Itoa(i)))
		}
		out[i] = raw
	}
	return with(data, "transcript_segments", out), nil
}

// uuid5URL is Python's str(uuid.uuid5(uuid.NAMESPACE_URL, name)).
func uuid5URL(name string) string {
	return uuid.NewSHA1(uuid.NameSpaceURL, []byte(name)).String()
}

// projectCaptureCoverage is Conversation._project_capture_coverage with
// utils/capture_evidence.ledger_bound_incomplete.
func projectCaptureCoverage(data map[string]any) map[string]any {
	evidence := asMap(data["capture_evidence"])
	coverage := asString(evidence["coverage"])
	if coverage == "incomplete" {
		lifetime := asMap(evidence["lifetime"])
		complete := asBool(lifetime["complete"])
		if evidence["proof"] == proofKind && complete && !truthy(evidence["conflicts"]) {
			coverage = "mapped"
		}
	}
	switch coverage {
	case "unknown", "incomplete", "mapped":
		return with(data, "capture_coverage", coverage)
	}
	return data
}

const proofKind = "committed_transcript_v1" // utils/committed_capture.PROOF_KIND

// projectExcludedSpeakers is Conversation._project_excluded_speakers with
// models/speaker_exclusion.receipt_excluded_speakers.
func projectExcludedSpeakers(data map[string]any) (map[string]any, error) {
	if _, ok := data["excluded_speakers"]; ok {
		return data, nil
	}
	receipt, ok := data["manual_speaker_assignments"].(map[string]any)
	if !ok {
		return data, nil
	}
	rejected, err := rejectedSpeakers(receipt)
	if err != nil {
		return nil, err
	}
	ids := []any{}
	keys := make([]int64, 0, len(rejected))
	for id := range rejected {
		keys = append(keys, id)
	}
	slices.Sort(keys)
	for _, id := range keys {
		if rejected[id] == "not_a_person" {
			ids = append(ids, id)
		}
	}
	return with(data, "excluded_speakers", ids), nil
}

// rejectedSpeakers is receipt_rejected_speakers: speaker id to its winning rejection's kind.
func rejectedSpeakers(receipt map[string]any) (map[int64]any, error) {
	decisions := map[int64][]map[string]any{}
	speakers := asMap(receipt["speakers"])
	for _, key := range sortedKeys(speakers) {
		entry, ok := speakers[key].(map[string]any)
		if !ok {
			continue
		}
		id, ok, err := pyInt(key)
		if err != nil {
			return nil, err
		}
		if ok {
			decisions[id] = append(decisions[id], entry)
		}
	}
	segments := asMap(receipt["segments"])
	for _, key := range sortedKeys(segments) {
		entry, ok := segments[key].(map[string]any)
		if !ok || truthy(entry["segment_only"]) {
			continue
		}
		switch id := entry["speaker_id"].(type) {
		case int64, int, bool:
			n, _ := number(id)
			decisions[int64(n)] = append(decisions[int64(n)], entry)
		}
	}
	rejected := map[int64]any{}
	for id, entries := range decisions {
		kind, wins, err := winningRejection(entries)
		if err != nil {
			return nil, err
		}
		if wins {
			rejected[id] = kind
		}
	}
	return rejected, nil
}

// winningRejection is one speaker's pass of receipt_rejected_speakers: the kind of the
// rejection that still wins, if one does. Python lets the later of two rejections at one
// generation win, by stored map order, which Go does not have; a tie between two different
// kinds is unproven.
func winningRejection(entries []map[string]any) (kind any, wins bool, err error) {
	var rejection map[string]any
	positive, current := -1.0, 0.0
	for _, entry := range entries {
		generation, err := generationOf(entry)
		if err != nil {
			return nil, false, err
		}
		if !truthy(entry["rejection"]) {
			positive = max(positive, generation)
			continue
		}
		body, ok := entry["rejection"].(map[string]any)
		if !ok {
			return nil, false, unproven("a rejection that is not a mapping")
		}
		switch {
		case rejection == nil || generation > current:
			rejection, current = body, generation
		case generation == current && body["kind"] != rejection["kind"]:
			return nil, false, unproven("two rejections of one speaker at one generation")
		}
	}
	if rejection == nil || positive > current {
		return nil, false, nil
	}
	return rejection["kind"], true, nil
}

func generationOf(entry map[string]any) (float64, error) {
	raw, ok := entry["generation"]
	if !ok {
		return 0, nil
	}
	if f, ok := number(raw); ok {
		return f, nil
	}
	return 0, invalid("receipt generation is not a number")
}

func sortedKeys(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for key := range m {
		keys = append(keys, key)
	}
	slices.Sort(keys)
	return keys
}
