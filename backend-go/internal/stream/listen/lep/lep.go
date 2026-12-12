// Package lep encodes and decodes LEP1, the listen edge protocol between listend and the
// Python listen handler. docs/contracts/listen-edge-v1.md is the specification; the golden
// vectors beside it are its tests. This package does no I/O and keeps no session state.
package lep

import "math"

// Wire sizes and limits, in bytes unless named otherwise.
const (
	// HeaderSize is magic, type, flags, seq, n and rate.
	HeaderSize = 16
	// FrameEntrySize is one frame's recv_unix_ns, raw_len, pcm_len and claim_len.
	FrameEntrySize = 16
	// MaxFrameBytes bounds a frame's raw bytes and its claim: their lengths are u16.
	MaxFrameBytes = math.MaxUint16
	// MaxFrames bounds a batch's frame count, a u16.
	MaxFrames = math.MaxUint16
	// MaxTinyBytes is the largest binary message that travels as a tiny batch.
	MaxTinyBytes = 2
	// VADWindow is the number of 16 kHz samples one probability covers.
	VADWindow = 512
	// RateWide and RateNarrow are the two decoded sample rates LEP1 carries.
	RateWide   = 16000
	RateNarrow = 8000

	vadHeaderSize  = 10
	typeAudioBatch = 0x01
)

const magic = "LEP1"

// Flag bits. Bits 4 to 7 are not defined in v1.
const (
	flagTiny         = 1 << 0
	flagDecodeFailed = 1 << 1
	flagVAD          = 1 << 2
	flagGap          = 1 << 3
	knownFlags       = flagTiny | flagDecodeFailed | flagVAD | flagGap
)

// Kind is what a batch carries. A batch is exactly one kind.
type Kind uint8

const (
	// KindAudio is an ordinary batch of decoded frames.
	KindAudio Kind = iota
	// KindTiny is one binary message of at most MaxTinyBytes, sent alone and never decoded.
	KindTiny
	// KindDecodeFailed is one frame the decoder rejected, sent alone with no PCM.
	KindDecodeFailed
)

// Kinds lists every Kind.
func Kinds() []Kind { return []Kind{KindAudio, KindTiny, KindDecodeFailed} }

func (k Kind) String() string {
	switch k {
	case KindAudio:
		return "audio"
	case KindTiny:
		return "tiny"
	case KindDecodeFailed:
		return "decode_failed"
	}
	return "unknown"
}

// Frame is one client binary message and what the edge made of it. Decode returns slices
// that alias the message.
type Frame struct {
	// RecvUnixNano is the wall-clock time the edge received the message.
	RecvUnixNano int64
	// Raw is the message exactly as the client sent it.
	Raw []byte
	// Claim is the client's capture_evidence_frame text this message consumed, or empty.
	Claim []byte
	// PCM is the decoder's PCM16LE mono output, exactly as Python's decoder would produce it.
	PCM []byte
}

// VAD is the voice-activity block of a batch. A batch has one when Probs is not empty.
type VAD struct {
	// FirstWindowSample is the session sample, on the 16 kHz grid, where Probs[0] starts.
	FirstWindowSample uint64
	// Probs holds one probability in [0, 1] per VADWindow samples.
	Probs []float32
}

// Batch is one LEP1 AudioBatch message.
type Batch struct {
	Kind Kind
	// Gap is flush_reason_gap: the batch was flushed because its stream paused.
	Gap bool
	// Seq is the session's batch sequence: 0 first, then one more each batch.
	Seq uint32
	// Rate is the decoded sample rate, RateWide or RateNarrow.
	Rate   uint32
	Frames []Frame
	VAD    VAD
}

// Fault is why a batch is not valid LEP1. The decoder reports the first fault in the
// contract's validation order; the encoder refuses a batch for the same faults.
type Fault uint8

const (
	// FaultTruncated means the message ends before a declared part.
	FaultTruncated Fault = iota
	// FaultBadMagic means the message does not start with "LEP1".
	FaultBadMagic
	// FaultUnknownType means the type byte is not AudioBatch.
	FaultUnknownType
	// FaultUnknownFlags means a flag bit v1 does not define is set.
	FaultUnknownFlags
	// FaultFlagConflict means flags that exclude each other, or a single-frame kind with n != 1.
	FaultFlagConflict
	// FaultEmptyBatch means n is 0.
	FaultEmptyBatch
	// FaultBadRate means the rate is not 16000 or 8000.
	FaultBadRate
	// FaultLengthMismatch means a frame's lengths contradict its kind.
	FaultLengthMismatch
	// FaultBadVAD means an empty VAD block, VAD at 8 kHz, or a probability outside [0, 1].
	FaultBadVAD
	// FaultTrailingBytes means bytes remain after the last part.
	FaultTrailingBytes
	// FaultTooLarge means a length does not fit its field. Only the encoder reports it.
	FaultTooLarge
)

// Faults lists every Fault.
func Faults() []Fault {
	return []Fault{
		FaultTruncated, FaultBadMagic, FaultUnknownType, FaultUnknownFlags, FaultFlagConflict, FaultEmptyBatch,
		FaultBadRate, FaultLengthMismatch, FaultBadVAD, FaultTrailingBytes, FaultTooLarge,
	}
}

// String is the error class name the golden vectors use.
func (f Fault) String() string {
	switch f {
	case FaultTruncated:
		return "truncated"
	case FaultBadMagic:
		return "bad_magic"
	case FaultUnknownType:
		return "unknown_type"
	case FaultUnknownFlags:
		return "unknown_flags"
	case FaultFlagConflict:
		return "flag_conflict"
	case FaultEmptyBatch:
		return "empty_batch"
	case FaultBadRate:
		return "bad_rate"
	case FaultLengthMismatch:
		return "length_mismatch"
	case FaultBadVAD:
		return "bad_vad"
	case FaultTrailingBytes:
		return "trailing_bytes"
	case FaultTooLarge:
		return "too_large"
	}
	return "unknown"
}

// FormatError reports an invalid batch. It carries the fault and nothing from the message.
type FormatError struct {
	Fault Fault
}

func (e *FormatError) Error() string { return "lep1 batch: " + e.Fault.String() }

func fault(f Fault) error { return &FormatError{Fault: f} }

// shape checks what the header alone decides, in the contract's order from step 5. It is
// shared by the decoder and the encoder so they refuse the same batches.
func shape(kind Kind, gap, vad bool, n int, rate uint32) error {
	single := kind == KindTiny || kind == KindDecodeFailed
	if single && (gap || vad) {
		return fault(FaultFlagConflict)
	}
	if n == 0 {
		return fault(FaultEmptyBatch)
	}
	if single && n != 1 {
		return fault(FaultFlagConflict)
	}
	if rate != RateWide && rate != RateNarrow {
		return fault(FaultBadRate)
	}
	if vad && rate != RateWide {
		return fault(FaultBadVAD)
	}
	return nil
}

// frameFits says whether a frame's lengths agree with its batch's kind.
func frameFits(kind Kind, rawLen, pcmLen int) bool {
	switch kind {
	case KindTiny:
		return rawLen <= MaxTinyBytes && pcmLen == 0
	case KindDecodeFailed:
		return rawLen > MaxTinyBytes && pcmLen == 0
	case KindAudio:
		return rawLen > MaxTinyBytes
	}
	return false
}

func probabilityOK(p float32) bool { return p >= 0 && p <= 1 }
