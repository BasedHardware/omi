package speakerstail

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"math"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func invalid(loc string, field ...string) *apix.Error {
	path := []any{loc}
	for _, name := range field {
		path = append(path, name)
	}
	return apix.Invalid(apix.Issue{Type: "value_error", Loc: path, Msg: "Invalid value"})
}

func body(data []byte, v any, strict bool) *apix.Error {
	data = bytes.TrimSpace(data)
	if !utf8.Valid(data) || !json.Valid(data) {
		return apix.BadJSON(0)
	}
	if data[0] != '{' {
		return invalid("body")
	}
	d := json.NewDecoder(bytes.NewReader(data))
	if strict {
		d.DisallowUnknownFields()
	}
	if err := d.Decode(v); err != nil {
		return invalid("body")
	}
	return nil
}

func length(s string, low, high int) bool {
	n := utf8.RuneCountInString(s)
	return n >= low && n <= high
}

func optional(s *string, low, high int) bool { return s == nil || length(*s, low, high) }

func oneOf(s string, values ...string) bool { return slices.Contains(values, s) }

func validID(s string) bool {
	if len(s) > 1500 || oneOf(s, "", ".", "..") || strings.Contains(s, "/") || !utf8.ValidString(s) {
		return false
	}
	if len(s) < 4 || !strings.HasPrefix(s, "__") || !strings.HasSuffix(s, "__") {
		return true
	}
	return len(s) > 6 && strings.HasPrefix(s, "__id") && strings.Trim(s[4:len(s)-2], "0123456789") == ""
}

func person(in apix.Input) (string, *apix.Error) {
	id := in.Path("person_id")
	if !validID(id) {
		return "", refusal(422, "invalid person_id")
	}
	return id, nil
}

func conversation(in apix.Input) (string, *apix.Error) {
	id := in.Path("conversation_id")
	if !validID(id) {
		return "", refusal(422, "invalid conversation_id")
	}
	return id, nil
}

func restoreInput(in apix.Input) (Speaker, *apix.Error) {
	id, e := conversation(in)
	raw := in.Path("speaker_id")
	whole, frac, dot := strings.Cut(strings.TrimSpace(raw), ".")
	n, err := strconv.Atoi(whole)
	if err != nil || dot && (frac == "" || strings.Trim(frac, "0") != "") {
		return Speaker{}, apix.Invalid(apix.Issue{Type: "int_parsing", Loc: []any{"path", "speaker_id"}, Msg: "Input should be a valid integer, unable to parse string as an integer", Input: raw})
	}
	return Speaker{id, n}, e
}

func speaker(in apix.Input) (Speaker, *apix.Error) {
	id, e := conversation(in)
	n, err := strconv.Atoi(in.Path("speaker_id"))
	if err != nil {
		return Speaker{}, invalid("path", "speaker_id")
	}
	return Speaker{id, n}, e
}

func reject(in apix.Input) (Rejection, *apix.Error) {
	var r Rejection
	if e := body(in.Body, &r, false); e != nil {
		return r, e
	}
	sp, e := speaker(in)
	r.Speaker = sp
	if e != nil {
		return r, e
	}
	if !oneOf(r.Kind, "not_me", "not_person", "not_a_person") || r.SegmentIDs != nil && len(r.SegmentIDs) == 0 {
		return r, invalid("body")
	}
	switch {
	case r.Kind != "not_person":
		r.PersonID = nil
	case r.PersonID == nil || strings.TrimSpace(*r.PersonID) == "":
		return r, invalid("body", "person_id")
	case !validID(*r.PersonID):
		return r, refusal(400, "invalid person_id")
	}
	return r, nil
}

func query(in apix.Input, key string) *string {
	if in.Query == nil {
		return nil
	}
	v := in.Query(key)
	if len(v) == 0 {
		return nil
	}
	return &v[len(v)-1]
}

func value(p *string) string {
	if p == nil {
		return ""
	}
	return *p
}

func list(in apix.Input) (bool, *apix.Error) {
	v := query(in, "owner_excerpt")
	if v == nil {
		return false, nil
	}
	switch strings.ToLower(*v) {
	case "1", "on", "yes", "y", "true", "t":
		return true, nil
	case "0", "off", "no", "n", "false", "f":
		return false, nil
	}
	return false, invalid("query", "owner_excerpt")
}

func window(in apix.Input) (Window, *apix.Error) {
	w := Window{ConversationID: value(query(in, "conversation_id")), PromptID: query(in, "prompt_id"), EvidenceID: query(in, "evidence_id")}
	if !length(w.ConversationID, 1, 128) || !validID(w.ConversationID) {
		return w, invalid("query", "conversation_id")
	}
	if !optional(w.PromptID, 0, 64) || !optional(w.EvidenceID, 0, 64) {
		return w, invalid("query")
	}
	for _, k := range []string{"start", "end"} {
		n, err := strconv.ParseFloat(value(query(in, k)), 64)
		if err != nil || math.IsNaN(n) || math.IsInf(n, 0) || n < 0 || k == "end" && n == 0 {
			return w, invalid("query", k)
		}
		if k == "start" {
			w.Start = n
		} else {
			w.End = n
		}
	}
	if w.End <= w.Start || w.End-w.Start > 12 {
		return w, refusal(400, "Clip must be at most 12 seconds")
	}
	return w, nil
}

// PromptID matches the truncated Python SHA-256 prompt key.
func PromptID(id string, speakerID int, kind string) string {
	digest := sha256.Sum256([]byte(fmt.Sprintf("%s:%d:%s", id, speakerID, kind)))
	return fmt.Sprintf("%x", digest[:12])
}

func answer(in apix.Input) (Answer, *apix.Error) {
	var a Answer
	if e := body(in.Body, &a, true); e != nil {
		return a, e
	}
	if !length(a.PromptID, 1, 64) || !length(a.ConversationID, 1, 128) || !validID(a.ConversationID) ||
		a.SpeakerID == nil || *a.SpeakerID < 0 || len(a.SegmentIDs) < 1 || len(a.SegmentIDs) > 50 ||
		!optional(a.PersonID, 0, 128) || !optional(a.SuggestedPersonID, 0, 128) || !optional(a.Name, 2, 40) || !optional(a.EvidenceID, 0, 64) ||
		!oneOf(a.Kind, "owner_check", "confirm_person", "identify") || !oneOf(a.Origin, "auto_user", "auto_person", "unnamed") ||
		!oneOf(a.Answer, "me", "not_me", "person", "new_person", "someone_else", "skip", "not_a_person") {
		return a, invalid("body")
	}
	if a.Kind == "owner_check" {
		if !oneOf(a.Answer, "me", "not_me", "skip") || a.PersonID != nil || a.Name != nil || a.SuggestedPersonID != nil {
			return a, refusal(400, "Owner questions accept only Yes, No or Skip")
		}
		if value(a.EvidenceID) == "" {
			return a, refusal(409, "Owner question needs played excerpt evidence")
		}
		return a, nil
	}
	return naming(a)
}

func naming(a Answer) (Answer, *apix.Error) {
	const msg = "Owner excerpt cannot authorize a naming answer"
	if a.PromptID == PromptID(a.ConversationID, *a.SpeakerID, "owner_check") {
		return a, refusal(409, msg)
	}
	if a.EvidenceID != nil {
		return a, refusal(400, msg)
	}
	if a.Answer == "not_me" {
		return a, refusal(400, "not_me is not a valid answer for "+a.Kind)
	}
	if a.Answer == "someone_else" {
		if value(a.PersonID) != "" {
			a.Answer = "person"
		} else if value(a.Name) != "" {
			a.Answer = "new_person"
		}
	}
	if a.Answer == "person" && !validID(value(a.PersonID)) {
		return a, refusal(400, "person_id is required")
	}
	if a.Answer == "new_person" && !length(strings.TrimSpace(value(a.Name)), 2, 40) {
		return a, refusal(400, "name is required")
	}
	if a.Answer == "someone_else" && a.Kind == "confirm_person" && !validID(value(a.SuggestedPersonID)) {
		return a, refusal(400, "person_id is required")
	}
	return a, nil
}

func voice(v *Voice) bool {
	return v == nil || length(v.SpeakerIDScope, 1, 256) && length(v.StreamSpeaker, 1, 100)
}

func edit(in apix.Input) (Edit, *apix.Error) {
	id, e := conversation(in)
	r := Edit{ID: id, WholeRecording: true, UseForSpeechTraining: true}
	if e != nil {
		return r, e
	}
	if err := body(in.Body, &r.Rename, false); err != nil {
		return r, err
	}
	if (len(r.Selections) > 0) == (r.Voice != nil) || len(r.Selections) > 100 || !voice(r.Voice) || r.IsUser && value(r.PersonID) != "" {
		return r, invalid("body")
	}
	for _, s := range r.Selections {
		if !length(s.ConversationID, 1, 200) || !validID(s.ConversationID) || len(s.SegmentIDs) < 1 || len(s.SegmentIDs) > 10000 || !voice(s.Voice) {
			return r, invalid("body", "selections")
		}
	}
	return r, nil
}
