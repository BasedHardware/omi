package speech

import (
	"cmp"
	"encoding/json"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"regexp"
	"slices"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
)

// Answers Python's modulate_language_hint gives for the same inputs.
func TestModulateLanguageHintMatchesPython(t *testing.T) {
	t.Parallel()
	for in, want := range map[string]string{
		"he": "he", "HE": "he", "he-IL": "he", "he_IL": "he", " he ": "he", "iw": "he", "IW": "he",
		"in": "id", "In-ID": "id", "fil": "tl", "fil-PH": "tl", "nb": "no", "nn": "no",
		"zh-HK": "zh", "zh-Hant": "zh", "ja": "ja", "ar": "ar",
		"en": "", "en-US": "", "pt": "", "es": "", "uk": "", "multi": "", "auto": "", "und": "", "unknown": "",
		"": "", " ": "", "xx": "", "he il": "", "hebrew": "",
	} {
		if got := ModulateLanguageHint(in); got != want {
			t.Errorf("ModulateLanguageHint(%q) = %q, want %q", in, got, want)
		}
	}
}

// The hintable codes are Python's Velma-2 languages that batch Parakeet cannot serve,
// read from the policy module the serving backend runs.
func TestModulateHintCodesMatchPython(t *testing.T) {
	t.Parallel()
	src, err := os.ReadFile("../../../../backend/config/stt_provider_policy.py")
	if err != nil {
		t.Fatal(err)
	}
	comment := regexp.MustCompile(`(?m)#.*$`)
	// block returns the first group of pattern in text with # comments removed, so a quoted
	// word in a comment is never read as a code.
	block := func(text, pattern string) string {
		t.Helper()
		found := regexp.MustCompile(pattern).FindStringSubmatch(text)
		if found == nil {
			t.Fatalf("%s not found in stt_provider_policy.py", pattern)
		}
		return comment.ReplaceAllString(found[1], "")
	}
	python := string(src)
	quoted := regexp.MustCompile(`'([^']+)'`)
	codes := func(text string) []string {
		var out []string
		for _, m := range quoted.FindAllStringSubmatch(text, -1) {
			out = append(out, m[1])
		}
		return out
	}
	// Each mapping is read only up to its closing brace at column 0.
	dict := func(name string) string {
		t.Helper()
		return block(python, `(?s)\n`+name+`: [^\n]*= \{(.*?)\n\}`)
	}
	modulate := codes(block(python, `(?s)\nMODULATE_SUPPORTED_LANGUAGES: [^\n]*= frozenset\(\s*\{(.*?)\}\s*\)`))
	model := block(dict("PARAKEET_MODEL_BY_SURFACE"), `STTServingSurface\.PRERECORDED: '([^']+)'`)
	parakeet := codes(block(dict("PARAKEET_SUPPORTED_LANGUAGES_BY_MODEL"),
		`(?s)'`+regexp.QuoteMeta(model)+`': frozenset\(\s*\{(.*?)\}\s*\)`))
	aliases := map[string]string{}
	pairs := regexp.MustCompile(`'([^']+)': '([^']+)'`)
	for _, m := range pairs.FindAllStringSubmatch(dict("MODULATE_LANGUAGE_HINT_ALIASES"), -1) {
		aliases[m[1]] = m[2]
	}
	if len(modulate) == 0 || len(parakeet) == 0 || len(aliases) == 0 {
		t.Fatalf("parsed %d Velma, %d Parakeet codes and %d aliases", len(modulate), len(parakeet), len(aliases))
	}
	var want []string
	for _, code := range modulate {
		if code != "multi" && !slices.Contains(parakeet, code) {
			want = append(want, code)
		}
	}
	slices.Sort(want)
	if got := slices.Sorted(slices.Values(modulateHintCodes())); !slices.Equal(got, want) {
		t.Fatalf("modulateHintCodes %v, Python's %v: copy Python's sets", got, want)
	}
	if got := modulateHintAliases(); !maps.Equal(got, aliases) {
		t.Fatalf("modulateHintAliases %v, Python's %v", got, aliases)
	}
	for _, code := range slices.Concat(modulate, parakeet, slices.Collect(maps.Keys(aliases))) {
		mapped := cmp.Or(aliases[code], code)
		want := ""
		if slices.Contains(modulate, mapped) && mapped != "multi" && !slices.Contains(parakeet, mapped) {
			want = mapped
		}
		if got := ModulateLanguageHint(code); got != want {
			t.Errorf("ModulateLanguageHint(%q) = %q, Python gives %q", code, got, want)
		}
	}
}

// A reserved upload names a language only for a gated LanguageHint that batch Parakeet
// cannot serve. The chunk's Language alone never reaches Velma-2.
func TestReservedSendsLanguageOnlyWhenGated(t *testing.T) {
	t.Parallel()
	languages := make(chan []string, 1)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if err := r.ParseMultipartForm(1024); err != nil {
			t.Error(err)
		}
		languages <- r.MultipartForm.Value["language"]
		w.Header().Set("Content-Type", "application/json")
		if _, err := w.Write([]byte(`{"duration_ms":1000,"utterances":[{"text":"hi","start_ms":0,"duration_ms":500,"speaker":1}]}`)); err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	modulate := &Modulate{endpoint: server.URL + modulatePath, key: byokManagedKey, http: server.Client()}
	a := queuetest.Admitting(t, "owner")
	for _, tc := range []struct {
		language, hint string
		want           []string
	}{
		{"he", "he", []string{"he"}},
		{"iw", "iw", []string{"he"}},
		{"he", "", nil},
		{"en", "en", nil},
		{"multi", "multi", nil},
	} {
		in := Request{Audio: []byte("RIFF synthetic audio"), Language: tc.language, LanguageHint: tc.hint}
		if _, err := modulate.SendReserved(t.Context(), a, in); err != nil {
			t.Fatal(err)
		}
		if got := <-languages; !slices.Equal(got, tc.want) {
			t.Errorf("language %q, hint %q sent language field %q, want %q", tc.language, tc.hint, got, tc.want)
		}
	}
}

// The rows are Python's (test_batch_vendor_language_metric.py): the reported language
// with the most text decides, and a reply that names none is unknown.
func TestOutcomeInMatchesPythonForBothVendors(t *testing.T) {
	t.Parallel()
	type piece struct{ text, language string }
	for _, tc := range []struct {
		requested string
		pieces    []piece
		want      LanguageOutcome
	}{
		{"he", []piece{{"synthetic", "he"}}, LanguageSame},
		{"he", []piece{{"synthetic", "he-IL"}}, LanguageSame},
		{"no", []piece{{"synthetic", "nb"}}, LanguageSame},
		{"he", []piece{{"synthetic", "ar"}}, LanguageOther},
		{"he", []piece{{"synthetic", "he"}, {"ok", "en"}, {"ok", "en"}}, LanguageSame},
		{"tr", []piece{{"ok", "tr"}, {"synthetic", "de"}}, LanguageOther},
		{"he", []piece{{"synthetic", ""}}, LanguageUnknown},
		{"he", []piece{{"synthetic", "und"}}, LanguageUnknown},
	} {
		var utterances, tokens []map[string]any
		for i, p := range tc.pieces {
			utterances = append(utterances, map[string]any{"text": p.text, "start_ms": i * 1000, "duration_ms": 800, "speaker": 1, "language": p.language})
			tokens = append(tokens, map[string]any{"text": " " + p.text, "start_ms": i * 1000, "end_ms": i*1000 + 800, "speaker": "1", "language": p.language})
		}
		body, err := json.Marshal(map[string]any{"text": "synthetic", "utterances": utterances})
		if err != nil {
			t.Fatal(err)
		}
		modulate, err := parseReply(body, tc.requested)
		if err != nil {
			t.Fatal(err)
		}
		if body, err = json.Marshal(map[string]any{"text": "synthetic", "tokens": tokens}); err != nil {
			t.Fatal(err)
		}
		var raw sonioxReply
		if err = json.Unmarshal(body, &raw); err != nil {
			t.Fatal(err)
		}
		soniox, err := sonioxTranscript(raw, tc.requested)
		if err != nil {
			t.Fatal(err)
		}
		for vendor, transcript := range map[string]Transcript{"modulate": modulate, "soniox": soniox} {
			if got := OutcomeIn(tc.requested, transcript.Utterances); got != tc.want {
				t.Errorf("%s asked %q, got %v: %q, want %q", vendor, tc.requested, tc.pieces, got, tc.want)
			}
		}
	}
}
