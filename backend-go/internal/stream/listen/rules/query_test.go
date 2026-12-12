package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

func TestParseQueryTakesPythonsDefaultsAndKeepsTheRawQueryUntouched(t *testing.T) {
	t.Parallel()
	q := rules.ParseQuery("")
	if q.Codec != "pcm8" || q.SampleRate != 8000 || q.Channels != 1 || q.Language != "en" || q.CustomSTT ||
		q.VADGate != rules.VADGateDefault || q.LocalPreview || q.ConversationRole != rules.RoleAmbient || q.Unparsed() {
		t.Fatalf("defaults: %+v", q)
	}
	raw := "codec=opus&sample_rate=16000&x=%zz&&uid=a+b"
	if got := rules.ParseQuery(raw).Raw; got != raw {
		t.Fatalf("Raw = %q, want the query exactly as sent", got)
	}
}

func TestParseQueryDecodesLikeStarlette(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		raw, codec, language string
	}{
		"plus is a space":                  {"language=en+US", "pcm8", "en US"},
		"percent escapes decode":           {"codec=op%75s&language=%65n", "opus", "en"},
		"an escaped key matches":           {"%63odec=opus", "opus", "en"},
		"a bad escape is kept":             {"codec=%zzopus&language=%4", "%zzopus", "%4"},
		"the last repeated value wins":     {"codec=aac&codec=opus", "opus", "en"},
		"a key without = has empty value":  {"codec&language", "", ""},
		"empty pieces are skipped":         {"&&codec=opus&", "opus", "en"},
		"only the first = splits":          {"language=a=b", "pcm8", "a=b"},
		"invalid UTF-8 becomes U+FFFD":     {"language=%ff", "pcm8", "�"},
		"adjacent malformed sequences":     {"language=%ff%ff&codec=%e2%82%ff", "��", "��"},
		"surrogate and partial rune":       {"language=%ed%a0%80&codec=%f0%90%80", "�", "���"},
		"a semicolon is not a separator":   {"codec=opus;language=fr", "opus;language=fr", "en"},
		"names are case sensitive":         {"Codec=opus", "pcm8", "en"},
		"an absent language stays default": {"codec=opus", "opus", "en"},
	}
	for name, c := range cases {
		q := rules.ParseQuery(c.raw)
		if q.Codec != c.codec || q.Language != c.language {
			t.Errorf("%s: codec %q language %q, want %q %q", name, q.Codec, q.Language, c.codec, c.language)
		}
	}
}

func TestParseQueryReadsOnlyTheValuesPythonHonours(t *testing.T) {
	t.Parallel()
	cases := map[string]func(q rules.Query) bool{
		"custom_stt=enabled":           func(q rules.Query) bool { return q.CustomSTT },
		"custom_stt=Enabled":           func(q rules.Query) bool { return !q.CustomSTT },
		"vad_gate=enabled":             func(q rules.Query) bool { return q.VADGate == rules.VADGateEnabled },
		"vad_gate=disabled":            func(q rules.Query) bool { return q.VADGate == rules.VADGateDisabled },
		"vad_gate=on":                  func(q rules.Query) bool { return q.VADGate == rules.VADGateDefault },
		"local_preview=enabled":        func(q rules.Query) bool { return q.LocalPreview },
		"local_preview=true":           func(q rules.Query) bool { return !q.LocalPreview },
		"conversation_role=meeting":    func(q rules.Query) bool { return q.ConversationRole == rules.RoleMeeting },
		"conversation_role=lecture":    func(q rules.Query) bool { return q.ConversationRole == rules.RoleAmbient },
		"channels=2&sample_rate=48000": func(q rules.Query) bool { return q.Channels == 2 && q.SampleRate == 48000 },
	}
	for raw, ok := range cases {
		if !ok(rules.ParseQuery(raw)) {
			t.Errorf("%s: parsed %+v", raw, rules.ParseQuery(raw))
		}
	}
}

func TestOnlyAPlainDecimalRateOrChannelCountIsParsed(t *testing.T) {
	t.Parallel()
	for raw, unparsed := range map[string]bool{
		"sample_rate=16000":                       false,
		"sample_rate=0":                           false,
		"sample_rate=016000":                      true,
		"sample_rate=%2B16000":                    true,
		"sample_rate=+16000":                      true,
		"sample_rate=16000.0":                     true,
		"sample_rate=1e4":                         true,
		"sample_rate=-1":                          true,
		"sample_rate=":                            true,
		"sample_rate=1000000000":                  true,
		"channels=one":                            true,
		"sample_rate=abc&sample_rate=16000":       false,
		"sample_rate=16000&sample_rate=abc":       true,
		"sample_rate=abc&channels=1":              true,
		"channels=x&sample_rate=16000&channels=1": false,
	} {
		q := rules.ParseQuery(raw)
		if q.Unparsed() != unparsed {
			t.Errorf("%s: Unparsed() = %v, want %v", raw, q.Unparsed(), unparsed)
		}
	}
}
