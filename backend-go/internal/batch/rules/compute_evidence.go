package rules

import (
	"encoding/json"
	"math"
	"strings"
)

const (
	vadSampleRate       = 16000
	maxVADAudioSeconds  = 7200
	vadDurationRounding = 0.1
)

// ValidFailureEvidence validates the two closed worker diagnostics and the
// padded retry evidence before a mutation (errors.py:24–32, scheduler.py:1060–1069,
// utils/observability/reasons.py:859–883,1041–1043).
func ValidFailureEvidence(ev ComputeEvidence) bool {
	switch ev.PaddedRetry {
	case "", "empty", "skipped_oversize", "skipped_long_speech":
	default:
		return false
	}
	if ev.WorkerFailure == nil {
		return true
	}
	var failure map[string]string
	if err := json.Unmarshal(ev.WorkerFailure, &failure); err != nil || len(failure) != 2 {
		return false
	}
	switch failure["stage"] {
	case "fetch_decode", "vad_windows", "word_clocks", "assemble_words", "asr_recovery":
	default:
		return false
	}
	switch failure["reason"] {
	case "staged_audio_invalid", "word_shape", "word_clock", "word_sequence",
		"vad_nonfinite", "vad_order", "vad_bounds", "empty_asr", "no_owned_words", "unsupported_language":
		return true
	default:
		return false
	}
}

// contracts.py:199–219,256–273,332–343. A nil measurement is unknown.
func validMeasuredSpeech(seconds *float64, duration float64) bool {
	return seconds == nil || (*seconds >= 0 &&
		*seconds <= min(maxVADAudioSeconds, duration+vadDurationRounding)+1.0/vadSampleRate)
}

// MaxMeasuredSpeech keeps the most speech any attempt measured: a later lower
// estimate cannot erase it (contracts.py:239–245).
func MaxMeasuredSpeech(prior, measured *float64) *float64 {
	if prior == nil || (measured != nil && *measured > *prior) {
		return measured
	}
	return prior
}

func validVADObservation(unit Unit, seconds *float64, vad *VADReceipt, inputURIHash string) bool {
	if !validMeasuredSpeech(seconds, unit.DurationSeconds) {
		return false
	}
	if vad == nil {
		return true
	}
	return seconds != nil && vad.Version == 1 && vad.State == "measured" && vad.SampleRateHz == vadSampleRate &&
		vad.CaptureSamples > 0 && vad.CaptureSamples <= maxVADAudioSeconds*vadSampleRate &&
		vad.SpeechSamples >= 0 && vad.SpeechSamples <= vad.CaptureSamples &&
		math.Abs(float64(vad.CaptureSamples)/vadSampleRate-unit.DurationSeconds) <= vadDurationRounding &&
		math.Abs(float64(vad.SpeechSamples)/vadSampleRate-*seconds) <= 1.0/vadSampleRate &&
		validLowerHex(inputURIHash, 64) && vad.InputURISHA256 == inputURIHash
}

// FailureSpeech is the speech a failed attempt measured in a chunk, or nil when
// its evidence is missing, incomplete, about another input or contradicts itself.
// The worker sends the voice detector's receipt together with its seconds.
func FailureSpeech(duration float64, ev ComputeEvidence, inputURIHash string) *float64 {
	if !validVADObservation(Unit{DurationSeconds: duration}, ev.SpeechSeconds, ev.VAD, inputURIHash) {
		return nil
	}
	return ev.SpeechSeconds
}

// HeldResultEvidence contains the validated observations from the held recovery
// artifact and row. The artifact reader checks the strict VAD spans and empty
// recognizer receipts against those same bytes before setting these facts.
type HeldResultEvidence struct {
	PriorSpeech, MeasuredSpeech *float64
	StrictVAD                   bool
	IndependentEmptyReceipts    bool
	LanguageGuarded             bool
	GuardedEmptyCloseEnabled    bool
	GuardedRecognizersExhausted bool
}

// HeldResultAllowed gates B13 recovery settlement; the shell still preserves
// the census if it refuses the result. contracts.py:213–242,
// recovery_disposition.py:125–191, config/batch_language_recovery.py:58–67,
// and database/batch_pipeline_quarantine_recovery.py:669–677.
func HeldResultAllowed(duration float64, outcome Outcome, e HeldResultEvidence) (bool, *float64) {
	if !validMeasuredSpeech(e.PriorSpeech, duration) || !validMeasuredSpeech(e.MeasuredSpeech, duration) {
		return false, nil
	}
	census := MaxMeasuredSpeech(e.PriorSpeech, e.MeasuredSpeech)
	switch outcome {
	case Success:
		return true, census
	case Silence:
		if !e.StrictVAD || e.MeasuredSpeech == nil || census == nil {
			return false, census
		}
		if e.IndependentEmptyReceipts {
			return math.RoundToEven(*census*vadSampleRate) < 512, census
		}
		return !e.LanguageGuarded && *census == 0, census
	case NoRecoverableSpeech:
		return !e.LanguageGuarded || (e.GuardedEmptyCloseEnabled && e.GuardedRecognizersExhausted), census
	default:
		return false, census
	}
}

func validWorkerImageDigest(digest string) bool {
	if digest == "" {
		return true
	}
	value, present := strings.CutPrefix(digest, "sha256:")
	return present && validLowerHex(value, 64)
}

func validLowerHex(s string, size int) bool {
	return len(s) == size && strings.IndexFunc(s, func(r rune) bool {
		return (r < '0' || r > '9') && (r < 'a' || r > 'f')
	}) == -1
}
