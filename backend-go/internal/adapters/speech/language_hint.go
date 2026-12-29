package speech

import (
	"slices"
	"strings"
	"unicode/utf8"
)

// ModulateLanguageHint is Python's modulate_language_hint
// (backend/config/stt_provider_policy.py): the ISO 639-1 code Velma-2 is told to
// transcribe in, or "" to keep its per-utterance auto-detection. Velma treats the
// hint as a hard instruction, so only a language batch Parakeet cannot serve is
// ever named; Parakeet languages, multi and unknown codes stay on auto-detect.
func ModulateLanguageHint(language string) string {
	code := baseCode(language)
	if !slices.Contains(modulateHintCodes(), code) {
		return ""
	}
	return code
}

// LanguageOutcome says whether a vendor reply came back in the requested language.
type LanguageOutcome string

// The closed set of outcomes: most text in the requested language, in another
// one, or in a reply that names no language.
const (
	LanguageSame    LanguageOutcome = "same"
	LanguageOther   LanguageOutcome = "other"
	LanguageUnknown LanguageOutcome = "unknown"
)

// CountedLanguages is the closed set of requested languages whose outcome is
// counted: Python's COUNTED_LANGUAGES, the ones batch Parakeet cannot serve.
func CountedLanguages() []string { return modulateHintCodes() }

// OutcomeIn is Python's vendor_language_outcome: the reported language with the
// most text decides. requested is one of CountedLanguages.
func OutcomeIn(requested string, lines []Utterance) LanguageOutcome {
	spoken := make(map[string]int)
	order := make([]string, 0, 1)
	for _, line := range lines {
		code := baseCode(line.Language)
		if slices.Contains([]string{"", "multi", "auto", "und", "unknown"}, code) {
			continue
		}
		if _, found := spoken[code]; !found {
			order = append(order, code)
		}
		spoken[code] += utf8.RuneCountInString(line.Text)
	}
	if len(order) == 0 {
		return LanguageUnknown
	}
	main := order[0]
	for _, code := range order {
		if spoken[code] > spoken[main] {
			main = code
		}
	}
	if main == requested {
		return LanguageSame
	}
	return LanguageOther
}

func baseCode(language string) string {
	code, _, _ := strings.Cut(strings.TrimSpace(language), "-")
	code, _, _ = strings.Cut(code, "_")
	code = strings.ToLower(code)
	if alias, ok := modulateHintAliases()[code]; ok {
		return alias
	}
	return code
}

// modulateHintCodes is Python's MODULATE_SUPPORTED_LANGUAGES without multi and the
// languages of the batch Parakeet model (nvidia/parakeet-tdt-0.6b-v3).
// TestModulateHintCodesMatchPython fails when either Python set drifts.
func modulateHintCodes() []string {
	return []string{
		"af", "ar", "az", "be", "bn", "bs", "ca", "cy", "eu", "fa", "gl", "gu", "he", "hi", "id", "ja", "kk", "kn",
		"ko", "mk", "ml", "mr", "ms", "no", "pa", "sq", "sr", "sw", "ta", "te", "th", "tl", "tr", "ur", "vi", "zh",
	}
}

// modulateHintAliases is Python's MODULATE_LANGUAGE_HINT_ALIASES: legacy and
// regional codes Velma-2 knows under another ISO 639-1 code.
func modulateHintAliases() map[string]string {
	return map[string]string{"iw": "he", "in": "id", "fil": "tl", "nb": "no", "nn": "no"}
}
