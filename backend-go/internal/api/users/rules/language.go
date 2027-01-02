// Package rules contains the profile settings decisions shared by the users routes.
package rules

import (
	"strings"
	"unicode"
	"unicode/utf8"
)

// Language resolves legacy names and preserves a supported region or script.
func Language(raw string) (code string, single bool) {
	candidate := strings.TrimSpace(raw)
	base, tail, _ := strings.Cut(strings.ReplaceAll(candidate, "_", "-"), "-")
	base = strings.ToLower(base)
	if !accepted(base) || !validQualifier(tail) {
		base = alias(strings.ToLower(candidate))
		tail = ""
	}
	if base == "" {
		return "", false
	}
	if tail != "" {
		return base + "-" + tail, !multilingual(base)
	}
	return base, !multilingual(base)
}

func validQualifier(tail string) bool {
	if tail == "" {
		return true
	}
	length := utf8.RuneCountInString(tail)
	return length >= 2 && length <= 4 && strings.IndexFunc(tail, func(r rune) bool {
		return !unicode.IsLetter(r) && !unicode.IsNumber(r)
	}) == -1
}

func accepted(code string) bool {
	switch code {
	case "af", "ar", "az", "be", "bg", "bn", "bs", "ca", "cs", "cy", "da", "de", "el", "en", "es", "et", "eu", "fa", "fi", "fr", "gl", "gu", "he", "hi", "hr", "hu", "id", "it", "ja", "kk", "kn", "ko", "lt", "lv", "mk", "ml", "mr", "ms", "mt", "multi", "nl", "no", "pa", "pl", "pt", "ro", "ru", "sk", "sl", "sq", "sr", "sv", "sw", "ta", "te", "th", "tl", "tr", "uk", "ur", "vi", "zh":
		return true
	}
	return false
}

func multilingual(code string) bool {
	switch code {
	case "af", "ar", "az", "be", "bg", "bn", "bs", "ca", "cs", "cy", "da", "de", "el", "en", "es", "et", "eu", "fa", "fi", "fr", "gl", "gu", "he", "hi", "hr", "hu", "id", "it", "ja", "kk", "kn", "ko", "lt", "lv", "mk", "ml", "mr", "ms", "multi", "nl", "no", "pa", "pl", "pt", "ro", "ru", "sk", "sl", "sq", "sr", "sv", "sw", "ta", "te", "th", "tl", "tr", "uk", "ur", "vi", "zh":
		return true
	}
	return false
}

func alias(name string) string {
	return map[string]string{
		"afrikaans":            "af",
		"albanian":             "sq",
		"arabic":               "ar",
		"azerbaijani":          "az",
		"basque":               "eu",
		"belarusian":           "be",
		"bengali":              "bn",
		"bosnian":              "bs",
		"brazilian portuguese": "pt",
		"bulgarian":            "bg",
		"cantonese":            "zh",
		"catalan":              "ca",
		"chinese":              "zh",
		"chinese simplified":   "zh",
		"chinese traditional":  "zh",
		"croatian":             "hr",
		"czech":                "cs",
		"danish":               "da",
		"dutch":                "nl",
		"english":              "en",
		"estonian":             "et",
		"farsi":                "fa",
		"filipino":             "tl",
		"finnish":              "fi",
		"flemish":              "nl",
		"french":               "fr",
		"galician":             "gl",
		"german":               "de",
		"greek":                "el",
		"gujarati":             "gu",
		"hebrew":               "he",
		"hindi":                "hi",
		"hungarian":            "hu",
		"indonesian":           "id",
		"italian":              "it",
		"japanese":             "ja",
		"kannada":              "kn",
		"kazakh":               "kk",
		"korean":               "ko",
		"latvian":              "lv",
		"lithuanian":           "lt",
		"macedonian":           "mk",
		"malay":                "ms",
		"malayalam":            "ml",
		"maltese":              "mt",
		"mandarin":             "zh",
		"marathi":              "mr",
		"norwegian":            "no",
		"persian":              "fa",
		"polish":               "pl",
		"portuguese":           "pt",
		"punjabi":              "pa",
		"romanian":             "ro",
		"russian":              "ru",
		"serbian":              "sr",
		"simplified chinese":   "zh",
		"slovak":               "sk",
		"slovenian":            "sl",
		"spanish":              "es",
		"swahili":              "sw",
		"swedish":              "sv",
		"tagalog":              "tl",
		"tamil":                "ta",
		"telugu":               "te",
		"thai":                 "th",
		"turkish":              "tr",
		"ukrainian":            "uk",
		"urdu":                 "ur",
		"vietnamese":           "vi",
		"welsh":                "cy",
	}[name]
}

// Catalog returns the picker choices in client display order.
func Catalog() [][2]string {
	return [][2]string{
		{"en", "English"},
		{"en-US", "English (US)"},
		{"en-GB", "English (UK)"},
		{"en-AU", "English (Australia)"},
		{"en-NZ", "English (New Zealand)"},
		{"en-IN", "English (India)"},
		{"es", "Spanish"},
		{"es-419", "Spanish (Latin America)"},
		{"zh", "Chinese (Mandarin, Simplified)"},
		{"zh-CN", "Chinese (Mandarin, Simplified, CN)"},
		{"zh-Hans", "Chinese (Mandarin, Simplified, Hans)"},
		{"hi", "Hindi"},
		{"pt", "Portuguese"},
		{"pt-BR", "Portuguese (Brazil)"},
		{"pt-PT", "Portuguese (Portugal)"},
		{"ru", "Russian"},
		{"ja", "Japanese"},
		{"de", "German"},
		{"ar", "Arabic"},
		{"be", "Belarusian"},
		{"bn", "Bengali"},
		{"bs", "Bosnian"},
		{"bg", "Bulgarian"},
		{"ca", "Catalan"},
		{"zh-TW", "Chinese (Mandarin, Traditional)"},
		{"zh-Hant", "Chinese (Mandarin, Traditional, Hant)"},
		{"zh-HK", "Chinese (Cantonese, Traditional)"},
		{"hr", "Croatian"},
		{"cs", "Czech"},
		{"da", "Danish"},
		{"da-DK", "Danish (Denmark)"},
		{"nl", "Dutch"},
		{"et", "Estonian"},
		{"fi", "Finnish"},
		{"nl-BE", "Flemish"},
		{"fr", "French"},
		{"fr-CA", "French (Canada)"},
		{"de-CH", "German (Switzerland)"},
		{"el", "Greek"},
		{"he", "Hebrew"},
		{"hu", "Hungarian"},
		{"id", "Indonesian"},
		{"it", "Italian"},
		{"kn", "Kannada"},
		{"ko", "Korean"},
		{"ko-KR", "Korean (Korea)"},
		{"lv", "Latvian"},
		{"lt", "Lithuanian"},
		{"mk", "Macedonian"},
		{"ms", "Malay"},
		{"ml", "Malayalam"},
		{"mr", "Marathi"},
		{"no", "Norwegian"},
		{"fa", "Persian"},
		{"pa", "Punjabi"},
		{"pl", "Polish"},
		{"ro", "Romanian"},
		{"sr", "Serbian"},
		{"sk", "Slovak"},
		{"sl", "Slovenian"},
		{"sv", "Swedish"},
		{"sv-SE", "Swedish (Sweden)"},
		{"tl", "Tagalog"},
		{"ta", "Tamil"},
		{"te", "Telugu"},
		{"th", "Thai"},
		{"th-TH", "Thai (Thailand)"},
		{"tr", "Turkish"},
		{"uk", "Ukrainian"},
		{"ur", "Urdu"},
		{"vi", "Vietnamese"},
	}
}
