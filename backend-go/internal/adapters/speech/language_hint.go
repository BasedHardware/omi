package speech

import (
	"slices"
	"strings"
)

// ModulateLanguageHint is Python's modulate_language_hint
// (backend/config/stt_provider_policy.py): the ISO 639-1 code Velma-2 is told to
// transcribe in, or "" to keep its per-utterance auto-detection. Velma treats the
// hint as a hard instruction, so only a language batch Parakeet cannot serve is
// ever named; Parakeet languages, multi and unknown codes stay on auto-detect.
func ModulateLanguageHint(language string) string {
	code, _, _ := strings.Cut(strings.TrimSpace(language), "-")
	code, _, _ = strings.Cut(code, "_")
	code = strings.ToLower(code)
	if alias, ok := modulateHintAliases()[code]; ok {
		code = alias
	}
	if !slices.Contains(modulateHintCodes(), code) {
		return ""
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
