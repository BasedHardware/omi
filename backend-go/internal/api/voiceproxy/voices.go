package voiceproxy

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const defaultVoice = "Charon"

// Source: backend/config/assistant_voices.py at eac3c43b5b1d.
func assistantVoices() [30]string {
	return [...]string{
		"Zephyr", "Puck", "Charon", "Kore", "Fenrir", "Leda", "Orus", "Aoede",
		"Callirrhoe", "Autonoe", "Enceladus", "Iapetus", "Umbriel", "Algieba", "Despina",
		"Erinome", "Algenib", "Rasalgethi", "Laomedeia", "Achernar", "Alnilam", "Schedar",
		"Gacrux", "Pulcherrima", "Achird", "Zubenelgenubi", "Vindemiatrix", "Sadachbia",
		"Sadaltager", "Sulafat",
	}
}

// NormalizeVoice resolves an unknown or empty catalogue entry to Python's default.
func NormalizeVoice(value string) string {
	for _, id := range assistantVoices() {
		if value == id {
			return value
		}
	}
	return defaultVoice
}

type voice struct {
	ID   string `json:"id"`
	Name string `json:"name"`
}

type voiceCatalogue struct {
	Voices  []voice `json:"voices"`
	Default string  `json:"default_voice_id"`
}

func catalogue(context.Context, apix.Call, empty) (voiceCatalogue, error) {
	ids := assistantVoices()
	out := voiceCatalogue{Voices: make([]voice, 0, len(ids)), Default: defaultVoice}
	for _, id := range ids {
		out.Voices = append(out.Voices, voice{ID: id, Name: id})
	}
	return out, nil
}

type voicePreference struct {
	ID string `json:"voice_id"`
}

func jsonMediaType(value string) bool {
	if value == "" {
		return true
	}
	media, _, _ := strings.Cut(value, ";")
	main, sub, _ := strings.Cut(strings.ToLower(strings.TrimSpace(media)), "/")
	return main == "application" && (sub == "json" || strings.HasSuffix(sub, "+json"))
}

func voiceBody(in apix.Input) (any, *apix.Error) {
	if len(in.Body) == 0 {
		return nil, nil
	}
	if !jsonMediaType(in.Header("Content-Type")) {
		return string(in.Body), nil
	}
	raw := bytes.TrimPrefix(in.Body, []byte{0xef, 0xbb, 0xbf})
	if !utf8.Valid(raw) {
		return nil, &apix.Error{Status: 400, Reason: apix.ReasonBadJSON, Detail: "There was an error parsing the body"}
	}
	if !json.Valid(raw) {
		// FastAPI reports a zero-based character position, including EOF.
		var probe any
		err := json.Unmarshal(raw, &probe)
		offset := int64(len(raw))
		if syntax, ok := errors.AsType[*json.SyntaxError](err); ok && syntax.Error() != "unexpected end of JSON input" {
			offset = syntax.Offset - 1
		}
		return nil, apix.BadJSON(int64(utf8.RuneCount(raw[:offset])))
	}
	var body any
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	if err := decoder.Decode(&body); err != nil {
		return nil, apix.BadJSON(0)
	}
	return body, nil
}

func decodeVoice(in apix.Input) (string, *apix.Error) {
	body, err := voiceBody(in)
	if err != nil {
		return "", err
	}
	fields, ok := body.(map[string]any)
	if !ok {
		if body == nil {
			return "", apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
		}
		return "", apix.Invalid(apix.Issue{
			Type: "model_attributes_type", Loc: []any{"body"}, Input: body,
			Msg: "Input should be a valid dictionary or object to extract fields from",
		})
	}
	value, exists := fields["voice_id"]
	if !exists {
		return "", apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body", "voice_id"}, Msg: "Field required", Input: body})
	}
	id, ok := value.(string)
	if !ok {
		return "", apix.Invalid(apix.Issue{Type: "string_type", Loc: []any{"body", "voice_id"}, Msg: "Input should be a valid string", Input: value})
	}
	return id, nil
}

func (p Ports) getVoice(ctx context.Context, call apix.Call, _ empty) (voicePreference, error) {
	id, err := p.Voices.Get(ctx, call)
	return voicePreference{ID: id}, err
}

func (p Ports) setVoice(ctx context.Context, call apix.Call, id string) (voicePreference, error) {
	id, err := p.Voices.Set(ctx, call, id)
	return voicePreference{ID: id}, err
}
