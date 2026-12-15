package rowprep

import (
	"fmt"
	"maps"
	"slices"
	"strings"
)

// filterSegments is database/recurring_voice_privacy.filter_segments: a segment keeps its
// recurring_voice_id only while the owner still allows that voice to be suggested. It reads
// the owner's suggestable voices only when some segment carries a truthy id. A failed read
// denies every voice; only a spent read budget fails the row.
func filterSegments(segments []any, suggestable func() (map[string]bool, error)) error {
	linked := false
	for _, item := range segments {
		if segment, ok := item.(map[string]any); ok && truthy(segment["recurring_voice_id"]) {
			linked = true
			break
		}
	}
	if !linked {
		return nil
	}
	allowed := map[string]bool{}
	if suggestable != nil {
		read, err := suggestable()
		switch {
		case isBudget(err):
			return fmt.Errorf("rowprep: suggestable voices: %w", err)
		case err == nil:
			allowed = read
		}
	}
	for _, item := range segments {
		segment, ok := item.(map[string]any)
		if !ok {
			continue
		}
		id := segment["recurring_voice_id"]
		if !hashable(id) {
			return fmt.Errorf("rowprep: unhashable recurring_voice_id: %w", errPython)
		}
		if s, ok := id.(string); !ok || !allowed[s] {
			delete(segment, "recurring_voice_id")
		}
	}
	return nil
}

// revealManualAssignments is _reveal_manual_speaker_assignments_for_read: an unreadable or
// non-map receipt reads as {}, and a non-empty receipt relabels the transcript.
func revealManualAssignments(data map[string]any, reveal func(any, bool) (any, error)) error {
	raw, present := data["manual_speaker_assignments"]
	if !present {
		return nil
	}
	receipt := map[string]any{}
	if raw != nil {
		v, err := reveal(raw, truthy(data["manual_speaker_assignments_compressed"]))
		if unprovable(err) {
			return fmt.Errorf("rowprep: manual speaker assignments: %w", err)
		}
		if m, ok := v.(map[string]any); ok && err == nil {
			receipt = m
		}
	}
	data["manual_speaker_assignments"] = receipt
	segments, ok := data[fieldSegments].([]any)
	if len(receipt) == 0 || !ok {
		return nil
	}
	assigned, err := applyManualAssignments(segments, receipt)
	if err != nil {
		return err
	}
	data[fieldSegments] = assigned
	return nil
}

// section is _receipt_section: a wrong-typed section reads as empty.
func section(receipt map[string]any, key string) map[string]any {
	if m, ok := receipt[key].(map[string]any); ok {
		return m
	}
	return map[string]any{}
}

// applyManualAssignments is manual_speaker_assignments.apply_manual_assignments.
func applyManualAssignments(segments []any, receipt map[string]any) ([]any, error) {
	if len(section(receipt, "speakers")) == 0 && len(section(receipt, "segments")) == 0 &&
		len(section(receipt, "voices")) == 0 {
		return segments, nil
	}
	rejected, err := rejectedSpeakers(receipt)
	if err != nil {
		return nil, err
	}
	var result []any
	for index, item := range segments {
		segment, ok := item.(map[string]any)
		if !ok {
			return nil, fmt.Errorf("rowprep: manual assignment over a %T segment: %w", item, errPython)
		}
		labels, err := manualLabels(segment, receipt, rejected)
		if err != nil {
			return nil, err
		}
		if len(labels) == 0 {
			continue
		}
		if result == nil {
			result = slices.Clone(segments)
		}
		copied := maps.Clone(segment)
		maps.Copy(copied, labels)
		result[index] = copied
	}
	if result == nil {
		return segments, nil
	}
	return result, nil
}

// manualLabels returns the five fields the winning decision writes, or none when there is no
// decision, an excerpt "not me" spares another person, or the segment already carries them.
func manualLabels(segment, receipt map[string]any, rejected map[int64]map[string]any) (map[string]any, error) {
	decision, err := assignmentDecision(segment, receipt, rejected)
	if len(decision) == 0 || err != nil {
		return map[string]any{}, err
	}
	if truthy(decision["segment_only"]) {
		rejection, err := mapping(decision["rejection"])
		if err != nil {
			return nil, err
		}
		if equal(rejection["kind"], "not_me") && !truthy(segment["is_user"]) && truthy(segment["person_id"]) {
			return map[string]any{}, nil
		}
	}
	isUser, personID := truthy(decision["is_user"]), decision["person_id"]
	status := "unknown"
	if isUser {
		status = "user"
	} else if truthy(personID) {
		status = "not_user"
	}
	var source any
	if truthy(decision["person_id"]) || truthy(decision["is_user"]) {
		source = "manual"
		if equal(decision["source"], "carried") {
			source = "carried"
		}
	}
	if equal(segment["is_user"], isUser) && equal(segment["person_id"], personID) &&
		equal(segment["speaker_identity_status"], status) && segment["speaker_match_source"] == nil &&
		equal(segment["speaker_label_source"], source) {
		return map[string]any{}, nil
	}
	return map[string]any{
		"is_user": isUser, "person_id": personID, "speaker_identity_status": status,
		"speaker_match_source": nil, "speaker_label_source": source,
	}, nil
}

// assignmentDecision is manual_assignment_decision: the newest of the segment override, the
// whole-voice entry, a standing rejection and the recording-voice entry.
func assignmentDecision(segment, receipt map[string]any, rejected map[int64]map[string]any) (map[string]any, error) {
	id, speakerID := segment["id"], segment["speaker_id"]
	if !hashable(id) || !hashable(speakerID) {
		return nil, fmt.Errorf("rowprep: unhashable segment key: %w", errPython)
	}
	var bySegment, bySpeaker, negative map[string]any
	if s, ok := id.(string); ok {
		bySegment = asMap(section(receipt, "segments")[s])
	}
	bySpeaker = asMap(section(receipt, "speakers")[pyStr(speakerID)])
	if n, ok := integral(speakerID); ok {
		negative = rejected[n]
	}
	scope := segment["speaker_id_scope"]
	if bySpeaker != nil && equal(bySpeaker["source"], "carried") && !equal(bySpeaker["speaker_id_scope"], scope) {
		bySpeaker = nil
	}
	if bySpeaker != nil && equal(bySpeaker["source"], "recording_legacy") && truthy(scope) {
		bySpeaker = nil
	}
	if negative != nil && negative["speaker_id_scope"] != nil && !equal(negative["speaker_id_scope"], scope) {
		negative = nil
	}
	voice, err := recordingVoiceDecision(segment, receipt)
	if err != nil {
		return nil, err
	}
	var best map[string]any
	for _, decision := range []map[string]any{bySegment, bySpeaker, negative, voice} {
		if len(decision) == 0 {
			continue
		}
		if best == nil {
			best = decision
			continue
		}
		newer, err := compare(generation(decision), generation(best))
		if err != nil {
			return nil, err
		}
		if newer.gt() {
			best = decision
		}
	}
	return best, nil
}

// generation is entry.get('generation', 0).
func generation(entry map[string]any) any {
	if g, present := entry["generation"]; present {
		return g
	}
	return int64(0)
}

// recordingVoiceDecision is recording_voice_decision: the receipt's entry for this recording's
// (scope, canonical speaker label) voice.
func recordingVoiceDecision(segment, receipt map[string]any) (map[string]any, error) {
	scope, label := segment["speaker_id_scope"], segment["speaker"]
	if !truthy(scope) || !truthy(label) {
		return map[string]any{}, nil
	}
	scopeJSON, err := compactJSON(scope)
	if err != nil {
		return nil, err
	}
	key := "[" + scopeJSON + "," + jsonString(canonicalSpeakerLabel(pyStr(label))) + "]"
	entry := asMap(section(receipt, "voices")[key])
	return entry, nil
}

// canonicalSpeakerLabel is speaker_identity.canonical_speaker_label: SPEAKER_02 is SPEAKER_2.
func canonicalSpeakerLabel(label string) string {
	digits, ok := strings.CutPrefix(label, "SPEAKER_")
	if !ok {
		return label
	}
	digits = strings.TrimSuffix(digits, "\n") // re's $ also matches before a final newline
	value, ok := decimalDigits(digits)
	if !ok {
		return label
	}
	return "SPEAKER_" + value
}

// rejectedSpeakers is speaker_exclusion.receipt_rejected_speakers: speaker id to the rejection
// that still stands, one no newer positive decision for that voice overrides.
func rejectedSpeakers(receipt map[string]any) (map[int64]map[string]any, error) {
	var order []int64
	decisions := map[int64][]map[string]any{}
	add := func(id int64, entry map[string]any) {
		if _, seen := decisions[id]; !seen {
			order = append(order, id)
		}
		decisions[id] = append(decisions[id], entry)
	}
	speakers := section(receipt, "speakers")
	for _, key := range sortedKeys(speakers) {
		entry, ok := speakers[key].(map[string]any)
		if id, isInt := parseInt(key); ok && isInt {
			add(id, entry)
		}
	}
	overrides := section(receipt, "segments")
	for _, key := range sortedKeys(overrides) {
		entry, ok := overrides[key].(map[string]any)
		if !ok || truthy(entry["segment_only"]) {
			continue
		}
		if id, isInt := intOrBool(entry["speaker_id"]); isInt {
			add(id, entry)
		}
	}
	rejected := map[int64]map[string]any{}
	for _, id := range order {
		rejection, err := standingRejection(decisions[id])
		if err != nil {
			return nil, err
		}
		if len(rejection) > 0 {
			rejected[id] = rejection
		}
	}
	return rejected, nil
}

func standingRejection(entries []map[string]any) (map[string]any, error) {
	var rejection map[string]any
	var positive any = int64(-1)
	for _, entry := range entries {
		g := generation(entry)
		if !truthy(entry["rejection"]) {
			newer, err := compare(g, positive)
			if err != nil {
				return nil, err
			}
			if newer.gt() {
				positive = g
			}
			continue
		}
		if rejection == nil {
			rejection = entry
			continue
		}
		order, err := compare(g, generation(rejection))
		if err != nil {
			return nil, err
		}
		if order.ge() {
			rejection = entry
		}
	}
	if rejection == nil {
		return map[string]any{}, nil
	}
	order, err := compare(positive, generation(rejection))
	if err != nil || !order.le() {
		return nil, err
	}
	return rejection, nil
}

const (
	fieldMatchScores    = "speaker_match_scores"
	maxSpeakersPerStage = 16
)

// revealMatchScores is _reveal_match_scores_for_read: any failure to read or validate the
// scores drops the field, except a value Go cannot prove, which fails the row.
func revealMatchScores(data map[string]any, reveal func(any, bool) (any, error)) error {
	raw, present := data[fieldMatchScores]
	if !present {
		return nil
	}
	v, err := reveal(raw, true)
	if unprovable(err) {
		return fmt.Errorf("rowprep: speaker match scores: %w", err)
	}
	if err == nil {
		if rows, err := normalizeScores(v); err == nil {
			data[fieldMatchScores] = rows
			return nil
		}
	}
	delete(data, fieldMatchScores)
	return nil
}

func scoreStages() []string { return []string{"capture", "sync", "resolution"} }

// normalizeScores is config/speaker_match_scores.normalize: validate every row, cut each scope
// to 128 characters, then merge.
func normalizeScores(v any) ([]any, error) {
	list, ok := v.([]any)
	if !ok {
		return nil, fmt.Errorf("rowprep: speaker scores must be a list: %w", errPython)
	}
	rows := make([]map[string]any, 0, len(list))
	for _, item := range list {
		row, ok := item.(map[string]any)
		stage := asString(row["stage"])
		if !ok || !slices.Contains(scoreStages(), stage) {
			return nil, fmt.Errorf("rowprep: invalid speaker score row: %w", errPython)
		}
		scope, present := row["speaker_id_scope"]
		if !present {
			scope = ""
		}
		text, isText := scope.(string)
		if _, isInt := integer(row["speaker_id"]); !isInt || !isText {
			return nil, fmt.Errorf("rowprep: invalid speaker score key: %w", errPython)
		}
		cut := maps.Clone(row)
		cut["speaker_id_scope"] = prefix(text, 128)
		rows = append(rows, cut)
	}
	return mergeScores(rows), nil
}

// mergeScores is merge(None, rows): the last row per (stage, scope, speaker) wins at the first
// one's place, and each stage keeps at most 16.
func mergeScores(rows []map[string]any) []any {
	type key struct {
		stage, scope string
		speaker      int64
	}
	var order []key
	latest := map[key]map[string]any{}
	for _, row := range rows {
		stage := asString(row["stage"])
		scope := asString(row["speaker_id_scope"])
		speaker, _ := integer(row["speaker_id"])
		k := key{stage, scope, speaker}
		if _, seen := latest[k]; !seen {
			order = append(order, k)
		}
		latest[k] = row
	}
	out := []any{}
	for _, stage := range scoreStages() {
		kept := 0
		for _, k := range order {
			if k.stage == stage && kept < maxSpeakersPerStage {
				out = append(out, latest[k])
				kept++
			}
		}
	}
	return out
}
