package rules_test

import (
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

func TestAdmitUsesTheEdgeOnlyForSupportedMonoAudioInTheCohort(t *testing.T) {
	t.Parallel()
	cases := map[string]struct {
		raw    string
		cohort bool
		want   rules.Admission
	}{
		"opus 16 kHz":                           {"codec=opus&sample_rate=16000", true, rules.AdmitEdge},
		"opus_fs320 16 kHz":                     {"codec=opus_fs320&sample_rate=16000", true, rules.AdmitEdge},
		"pcm16 16 kHz":                          {"codec=pcm16&sample_rate=16000", true, rules.AdmitEdge},
		"pcm8 by default at 8 kHz":              {"", true, rules.AdmitEdge},
		"pcm8 16 kHz":                           {"codec=pcm8&sample_rate=16000", true, rules.AdmitEdge},
		"an unparsed rate":                      {"codec=opus&sample_rate=16000.0", true, rules.PassUnparsed},
		"aac":                                   {"codec=aac&sample_rate=16000", true, rules.PassCodec},
		"lc3_fs1030":                            {"codec=lc3_fs1030&sample_rate=16000", true, rules.PassCodec},
		"an unknown codec Python treats as PCM": {"codec=wav&sample_rate=16000", true, rules.PassCodec},
		"two channels":                          {"codec=opus&sample_rate=16000&channels=2", true, rules.PassChannels},
		"zero channels":                         {"codec=opus&sample_rate=16000&channels=0", true, rules.PassChannels},
		"a rate Python refuses":                 {"codec=pcm16&sample_rate=16001", true, rules.PassAudioFormat},
		"opus at a non-Opus rate":               {"codec=opus&sample_rate=44100", true, rules.PassAudioFormat},
		"opus at 48 kHz":                        {"codec=opus&sample_rate=48000", true, rules.PassRate},
		"pcm16 at 8 kHz":                        {"codec=pcm16&sample_rate=8000", true, rules.PassRate},
		"custom STT":                            {"codec=opus&sample_rate=16000&custom_stt=enabled", true, rules.PassCustomSTT},
		"eligible but out of cohort":            {"codec=opus&sample_rate=16000", false, rules.PassCohort},
		"ineligible says why, not cohort":       {"codec=aac", false, rules.PassCodec},
	}
	for name, c := range cases {
		q := rules.ParseQuery(c.raw)
		if got := rules.Admit(&q, c.cohort); got != c.want {
			t.Errorf("%s: Admit = %s, want %s", name, got, c.want)
		}
	}
}

// The cases are backend/utils/transcribe_decisions.py:validate_audio_format's branches.
func TestPythonAcceptsAudioFormatMirrorsValidateAudioFormat(t *testing.T) {
	t.Parallel()
	cases := []struct {
		codec string
		rate  int
		want  bool
	}{
		{"pcm8", 8000, true}, {"pcm16", 11025, true}, {"pcm16", 44100, true}, {"aac", 32000, true},
		{"pcm16", 16001, false}, {"pcm8", 0, false}, {"pcm8", -8000, false},
		{"opus", 16000, true}, {"opus", 12000, true}, {"opus_fs320", 48000, true},
		{"opus", 44100, false}, {"opus_fs320", 11025, false}, {"opus", 22050, false},
		{"lc3", 16000, false}, {"lc3_fs1030", 16000, true}, {"anything", 16000, true},
	}
	for _, c := range cases {
		if got := rules.PythonAcceptsAudioFormat(c.codec, c.rate); got != c.want {
			t.Errorf("PythonAcceptsAudioFormat(%q, %d) = %v, want %v", c.codec, c.rate, got, c.want)
		}
	}
}

func TestEveryAdmissionHasAMetricName(t *testing.T) {
	t.Parallel()
	seen := map[string]bool{}
	for _, a := range rules.Admissions() {
		if a.String() == "unknown" || seen[a.String()] {
			t.Errorf("admission %d has name %q", a, a)
		}
		seen[a.String()] = true
	}
}
