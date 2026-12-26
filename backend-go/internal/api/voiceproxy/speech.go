package voiceproxy

import (
	"context"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const speechError apix.Reason = "speech_unavailable"

// SpeechRequest contains validated and trimmed text, style and provider voice.
type SpeechRequest struct{ Text, Style, Voice string }

// Speech admits a request against the local-day and rolling counters, then
// opens at most one provider response. Open must prime audio before returning.
type Speech interface {
	Admit(context.Context, apix.Call, int) (int, error)
	Open(context.Context, apix.Call, SpeechRequest) (Audio, int)
}

// Audio is either buffered legacy MP3 or a primed Gemini stream.
type Audio struct {
	Bytes  []byte
	Stream func(context.Context, apix.Call, apix.StreamWriter) error
}

// Synthesis keeps paid provider access separate from voice preferences.
func Synthesis(voices VoicePrefs, speech Speech, provider string, byok []string) apix.Unit {
	policy := apix.Policy{Effect: apix.EffectMutation, AuthActivity: apix.AuthWithActivityHooks, Auth: []apix.AuthClass{apix.AuthFirebaseUser, apix.AuthAdminKeyUID}, Deletion: apix.GateEnforced, RateLimit: apix.NoRateLimit(), Timeout: apix.TimeoutDefault, MaxBodyBytes: 1 << 20, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainChat, Headers: append([]string{"Content-Type"}, byok...), JSONBody: true}
	p := synthesis{voices, speech, provider, byok}
	return apix.Unit{Name: "desktop-speech", Reasons: []apix.Reason{VoiceStoreUnavailable, speechError}, Routes: []apix.Route{{Method: "POST", Pattern: "/v1/tts/synthesize", Policy: policy, Handle: p.handle}}}
}

type synthesis struct {
	voices   VoicePrefs
	speech   Speech
	provider string
	byok     []string
}

func speechFields(in apix.Input) (SpeechRequest, *apix.Error) {
	body, err := voiceBody(in)
	if err != nil {
		return SpeechRequest{}, err
	}
	if body == nil {
		return SpeechRequest{}, apix.Invalid(apix.Issue{Type: "missing", Loc: []any{"body"}, Msg: "Field required"})
	}
	fields, ok := body.(map[string]any)
	if !ok {
		return SpeechRequest{}, apix.Invalid(apix.Issue{Type: "model_attributes_type", Loc: []any{"body"}, Msg: "Input should be a valid dictionary or object to extract fields from", Input: body})
	}
	var issues []apix.Issue
	read := func(k string) string {
		v, exists := fields[k]
		if !exists {
			if k == "text" {
				issues = append(issues, apix.Issue{Type: "missing", Loc: []any{"body", k}, Msg: "Field required", Input: body})
			}
			return ""
		}
		if v == nil && k != "text" {
			return ""
		}
		s, valid := v.(string)
		if !valid {
			issues = append(issues, apix.Issue{Type: "string_type", Loc: []any{"body", k}, Msg: "Input should be a valid string", Input: v})
		}
		return s
	}
	r := SpeechRequest{Text: pythonStrip(read("text")), Voice: pythonStrip(read("voice_id")), Style: read("instructions")}
	if len(issues) > 0 {
		return SpeechRequest{}, apix.Invalid(issues...)
	}
	return r, nil
}

func failure(status int, msg string) (apix.Output, error) {
	return apix.Output{}, &apix.Error{Status: status, Detail: msg, Reason: speechError}
}

func (p synthesis) handle(ctx context.Context, c apix.Call, in apix.Input) (apix.Output, error) {
	for _, key := range p.byok {
		if in.Header(key) != "" {
			return failure(503, "BYOK requests are served by the Python backend")
		}
	}
	r, invalid := speechFields(in)
	if invalid != nil {
		return apix.Output{}, invalid
	}
	switch {
	case r.Text == "":
		return failure(400, "text is required")
	case utf8.RuneCountInString(r.Text) > 4096:
		return failure(400, "text is too long")
	case utf8.RuneCountInString(r.Style) > 1024:
		return failure(400, "instructions are too long")
	case p.provider != "gemini" && p.provider != "legacy":
		return failure(503, "TTS service is not configured")
	}
	r.Style = pythonStrip(r.Style)
	if r.Voice == "" {
		var err error
		r.Voice, err = p.voices.Get(ctx, c)
		if err != nil {
			return apix.Output{}, err
		}
	}
	if !validVoice(r.Voice) {
		return failure(400, "voice_id is not supported")
	}
	return p.synthesize(ctx, c, r)
}

func validVoice(v string) bool {
	if v == "" || utf8.RuneCountInString(v) > 128 {
		return false
	}
	for _, r := range v {
		if r != '-' && r != '_' && !unicode.IsLetter(r) && !unicode.IsNumber(r) {
			return false
		}
	}
	return true
}

func (p synthesis) synthesize(ctx context.Context, c apix.Call, r SpeechRequest) (apix.Output, error) {
	code, err := p.speech.Admit(ctx, c, utf8.RuneCountInString(r.Text)+utf8.RuneCountInString(r.Style))
	switch {
	case err != nil:
		return failure(503, "TTS rate limiting is unavailable")
	case code == 1:
		return failure(429, "TTS burst rate limit exceeded")
	case code == 2:
		return failure(429, "TTS daily character limit exceeded")
	}
	r.Voice = providerVoice(p.provider, r.Voice)
	audio, status := p.speech.Open(ctx, c, r)
	if status == 0 {
		if p.provider == "legacy" {
			return failure(503, "OpenAI TTS is not configured")
		}
		return failure(503, "TTS service is not configured")
	}
	if status != 200 {
		if p.provider == "legacy" {
			return failure(status, "OpenAI TTS request failed")
		}
		if status == 401 {
			status = 502
		}
		return failure(status, "Gemini TTS request failed")
	}
	return apix.Output{Status: 200, Header: map[string]string{"Content-Type": "audio/mpeg"}, Raw: audio.Bytes, StreamWithCall: audio.Stream}, nil
}

func providerVoice(provider, voice string) string {
	mapping := map[string]string{"alloy": "Schedar", "ash": "Charon", "ballad": "Sulafat", "coral": "Leda", "echo": "Iapetus", "fable": "Achird", "nova": "Zephyr", "onyx": "Orus", "sage": "Kore", "shimmer": "Aoede", "verse": "Puck", "marin": "Laomedeia", "cedar": "Gacrux"}
	if provider == "legacy" {
		if _, ok := mapping[voice]; ok {
			return voice
		}
		return "cedar"
	}
	if id, ok := mapping[strings.ToLower(voice)]; ok {
		return id
	}
	return NormalizeVoice(voice)
}
