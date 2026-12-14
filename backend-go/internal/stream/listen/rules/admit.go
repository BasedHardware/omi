package rules

import "slices"

// Admission is whether a session uses the edge and, if not, why. The values are a closed
// set so they can label a metric.
type Admission uint8

const (
	// AdmitEdge means the session uses the edge.
	AdmitEdge Admission = iota
	// PassUnparsed means sample_rate or channels is not a plain decimal.
	PassUnparsed
	// PassCodec means a codec the edge does not decode (aac, lc3, lc3_fs1030, or anything else).
	PassCodec
	// PassChannels means not exactly one channel.
	PassChannels
	// PassAudioFormat means Python's validate_audio_format refuses it, and Python closes 1003 itself.
	PassAudioFormat
	// PassRate means Python accepts the rate but LEP1 does not carry it.
	PassRate
	// PassCustomSTT means the client sends its own transcripts.
	PassCustomSTT
	// PassCohort means eligible, but the user is outside the rollout cohort.
	PassCohort
)

// Admissions lists every Admission.
func Admissions() []Admission {
	return []Admission{
		AdmitEdge, PassUnparsed, PassCodec, PassChannels, PassAudioFormat, PassRate, PassCustomSTT, PassCohort,
	}
}

func (a Admission) String() string {
	switch a {
	case AdmitEdge:
		return "edge"
	case PassUnparsed:
		return "unparsed"
	case PassCodec:
		return "codec"
	case PassChannels:
		return "channels"
	case PassAudioFormat:
		return "audio_format"
	case PassRate:
		return "rate"
	case PassCustomSTT:
		return "custom_stt"
	case PassCohort:
		return "cohort"
	}
	return "unknown"
}

// Admit decides whether a /v4/listen session uses the edge. Every reason but the cohort is
// checked first, so the reason for an out-of-cohort session still says whether it was
// eligible. Passthrough is always safe: Python then sees exactly what the client sent.
func Admit(q *Query, inCohort bool) Admission {
	switch {
	case q.Unparsed():
		return PassUnparsed
	case !slices.Contains(edgeCodecs(), q.Codec):
		return PassCodec
	case q.Channels != 1:
		return PassChannels
	case !PythonAcceptsAudioFormat(q.Codec, q.SampleRate):
		return PassAudioFormat
	case !slices.Contains(edgeRates(q.Codec), q.SampleRate):
		return PassRate
	case q.CustomSTT:
		return PassCustomSTT
	case !inCohort:
		return PassCohort
	default:
		return AdmitEdge
	}
}

func edgeCodecs() []string { return []string{"opus", "opus_fs320", "pcm16", "pcm8"} }

// edgeRates are the rates LEP1 carries for an edge codec: Opus and PCM16 at 16 kHz, PCM8 at
// 8 or 16 kHz.
func edgeRates(codec string) []int {
	if codec == "pcm8" {
		return []int{8000, 16000}
	}
	return []int{16000}
}

// PythonAcceptsAudioFormat mirrors backend/utils/transcribe_decisions.py:validate_audio_format,
// which Python checks against the codec as the client sent it.
func PythonAcceptsAudioFormat(codec string, rate int) bool {
	supported := []int{8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000}
	opus := []int{8000, 12000, 16000, 24000, 48000}
	switch {
	case !slices.Contains(supported, rate):
		return false
	case (codec == "opus" || codec == "opus_fs320") && !slices.Contains(opus, rate):
		return false
	default:
		return codec != "lc3"
	}
}
