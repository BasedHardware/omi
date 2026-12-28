package convwire

import (
	"strconv"
	"strings"
)

// serializeField runs a field_serializer on a field's serialized value.
func serializeField(model, field string, v any) any {
	if model != "Conversation" || field != "structured" {
		return v
	}
	data, ok := v.(*jobj)
	if !ok {
		return v
	}
	if claims, ok := data.get("note_claims").([]any); ok {
		data.put("note_claims", compactClaims(currentClaims(data, claims)))
	}
	return data
}

// currentClaims is models/note_claims.current_note_claims over the serialized note.
func currentClaims(note *jobj, claims []any) []*jobj {
	kept := []*jobj{}
	for _, raw := range claims {
		claim, ok := raw.(*jobj)
		if !ok {
			continue
		}
		target, okTarget := claim.get("target").(string)
		text, okText := claim.get("text").(string)
		if !okTarget || !strings.HasPrefix(target, "/") || !okText || pyStrip(text) == "" {
			continue
		}
		parts := strings.Split(target[1:], "/")
		if parts[0] == "note_claims" {
			continue
		}
		var value any = note
		for _, part := range parts {
			value = pointerStep(value, strings.ReplaceAll(strings.ReplaceAll(part, "~1", "/"), "~0", "~"))
		}
		if s, ok := value.(string); ok && strings.Contains(s, text) {
			kept = append(kept, claim)
		}
	}
	return kept
}

func pointerStep(value any, part string) any {
	switch v := value.(type) {
	case []any:
		if part == "" || (len(part) > 1 && part[0] == '0') || len(part) > len(strconv.Itoa(len(v))) {
			return nil
		}
		if i := digits(part); i >= 0 && i < len(v) {
			return v[i]
		}
		return nil
	case *jobj:
		return v.get(part)
	}
	return nil
}

// compactClaims is compact_claim_projection: drop null keys from each evidence source.
func compactClaims(claims []*jobj) []any {
	out := make([]any, len(claims))
	for i, claim := range claims {
		copied := newJobj()
		for _, key := range claim.keys {
			copied.put(key, claim.get(key))
		}
		if sources, ok := claim.get("evidence_sources").([]any); ok {
			compact := make([]any, len(sources))
			for j, s := range sources {
				source := asJobj(s)
				kept := newJobj()
				for _, key := range source.keys {
					if source.get(key) != nil {
						kept.put(key, source.get(key))
					}
				}
				compact[j] = kept
			}
			copied.put("evidence_sources", compact)
		}
		out[i] = copied
	}
	return out
}

// serializeHook runs a model's wrap model_serializer on its serialized dict.
func serializeHook(o *obj, out *jobj) error {
	switch o.m.name {
	case "Conversation":
		if v := asBool(o.vals["processing_deferred"]); !v && !o.set["processing_deferred"] {
			out.pop("processing_deferred")
		}
		for _, name := range []string{"live_summary", "home_step", "transcription_wait", "transcription_admission", "lock_reason",
			"processing_tier", "summary_on_open", "own_key_refusal"} {
			if o.vals[name] == nil {
				out.pop(name)
			}
		}
	case "Structured":
		for _, name := range []string{"meeting_type", "participants", "insights", "note_claims", "title_provenance",
			"salience", "gist"} {
			if !o.set[name] {
				out.pop(name)
			}
		}
	case "Section":
		if !o.set["kind"] {
			out.pop("kind")
		}
	case "TranscriptSegment":
		return segmentEvidence(o, out)
	}
	return nil
}

// segmentEvidence is TranscriptSegment._serialize_internal_evidence in JSON mode.
func segmentEvidence(o *obj, out *jobj) error {
	if o.vals["original_text"] == nil {
		out.pop("original_text")
	}
	out.put("speaker_label_source", projectSource(out.get("person_id"), out.get("is_user"),
		out.get("speaker_label_source"), out.get("speaker_match_source")))
	for _, key := range []string{"audio_alignment", "audio_capture_run", "voice_candidates", "recurring_voice_id"} {
		if o.vals[key] == nil {
			continue
		}
		v, err := serialize(o.vals[key])
		if err != nil {
			return err
		}
		out.put(key, v)
	}
	return nil
}
