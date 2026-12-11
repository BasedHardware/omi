// Package opusdec turns one listen client frame into the PCM16LE mono bytes Python's
// ListenReceiver produces for the same frame, byte for byte.
//
// The pure part (codec normalisation, Opus output capacity, pcm8 and pcm16) always builds.
// The Opus decoder is a cgo binding to libopus behind the build tag libopus; without it
// NewOpus returns ErrOpusUnavailable, so the static binaries and `make check` need no C
// toolchain or libopus.
package opusdec

import (
	"errors"
	"fmt"
)

// Codecs the decoder builds, after normalisation. Every other codec is refused.
const (
	CodecOpus  = "opus"
	CodecPCM8  = "pcm8"
	CodecPCM16 = "pcm16"
)

// opusMaxFrameMS is OPUS_MAX_FRAME_MS in backend/routers/listen/receiver.py: the longest
// packet Opus encodes.
const opusMaxFrameMS = 120

var (
	// ErrOpusUnavailable is returned by NewOpus in a build without libopus.
	ErrOpusUnavailable = errors.New("opusdec: built without libopus (build tag libopus)")
	// ErrClosed is returned by a decoder used after Close.
	ErrClosed = errors.New("opusdec: decoder is closed")
	// ErrUnsupportedCodec is returned by New for a codec the edge does not decode.
	ErrUnsupportedCodec = errors.New("opusdec: unsupported codec")
	// ErrUnalignedPCM16 reports a pcm16 frame that is not a whole number of samples.
	ErrUnalignedPCM16 = errors.New("opusdec: pcm16 frame is not sample-aligned")
)

// CodecFrame is Python's CodecFrameDecision: the decoder a client codec parameter builds.
// Zero LC3 fields stand for Python's None.
type CodecFrame struct {
	Codec              string
	LC3ChunkSize       int
	LC3FrameDurationUS int
}

// NormalizeCodecFrame mirrors normalize_codec_frame in backend/utils/transcribe_decisions.py.
// The _fsNNN suffix names a frame duration; Opus packets describe themselves, so opus_fs320
// builds the plain opus decoder and its frames are decoded exactly like opus frames.
func NormalizeCodecFrame(codec string) CodecFrame {
	switch codec {
	case "opus_fs320":
		return CodecFrame{Codec: CodecOpus}
	case "lc3_fs1030":
		return CodecFrame{Codec: "lc3", LC3ChunkSize: 30, LC3FrameDurationUS: 10000}
	default:
		return CodecFrame{Codec: codec}
	}
}

// DecodeCapacity mirrors opus_decode_capacity in backend/routers/listen/receiver.py: the
// output buffer, in samples, handed to opus_decode. It bounds the PCM of one frame; a
// shorter packet still decodes to its own length.
func DecodeCapacity(sampleRate int) int {
	return floorDiv(sampleRate, 1000) * opusMaxFrameMS
}

// floorDiv is Python's // for a positive divisor.
func floorDiv(a, b int) int {
	q := a / b
	if a%b != 0 && a < 0 {
		q--
	}
	return q
}

// AppendPCM8 appends the decoding of an unsigned 8-bit frame to dst, as Python's
// audioop.lin2lin(audioop.bias(frame, 1, -128), 1, 2): the bias wraps each byte to a signed
// sample, and lin2lin widens it to the high byte of a little-endian 16-bit sample.
func AppendPCM8(dst, frame []byte) []byte {
	start := len(dst)
	dst = append(dst, make([]byte, 2*len(frame))...)
	out := dst[start:]
	for i, b := range frame {
		out[2*i+1] = b ^ 0x80
	}
	return dst
}

// AppendPCM16 appends a pcm16 frame unchanged. The live receiver forwards these bytes as they
// arrive, odd length included; see ValidatePCM16.
func AppendPCM16(dst, frame []byte) []byte {
	return append(dst, frame...)
}

// ValidatePCM16 reports whether a mono pcm16 frame holds whole samples, the check
// raw_audio.decode_capture makes on archived audio. The live path does not reject such a
// frame, so a caller may count it but must still forward it.
func ValidatePCM16(frame []byte) error {
	if len(frame)%2 != 0 {
		return ErrUnalignedPCM16
	}
	return nil
}

// OpusError is a negative libopus status, the code opuslib.OpusError carries.
type OpusError struct {
	Code int
}

func (e *OpusError) Error() string {
	return fmt.Sprintf("opusdec: libopus %s (%d)", opusStatusText(e.Code), e.Code)
}

// opusStatusText names the statuses in opus_defines.h.
func opusStatusText(code int) string {
	switch code {
	case -1:
		return "invalid argument"
	case -2:
		return "buffer too small"
	case -3:
		return "internal error"
	case -4:
		return "corrupted stream"
	case -5:
		return "request not implemented"
	case -6:
		return "invalid state"
	case -7:
		return "memory allocation failed"
	default:
		return "unknown error"
	}
}

// Decoder decodes one session's frames in order. It keeps codec state between frames and is
// not safe for concurrent use: one session, one goroutine, one decoder.
type Decoder interface {
	// Decode appends the PCM16LE mono decoding of frame to dst. On error dst is returned
	// unchanged and the decoder keeps its state, as Python's does: the next frame decodes as
	// if the rejected one had not arrived.
	Decode(dst, frame []byte) ([]byte, error)
	// Close releases native resources. It is safe to call more than once.
	Close() error
}

// New builds the decoder Python's receiver builds for a client's codec and sample rate.
// Rates are validated upstream by the edge-admission rules; libopus itself refuses a rate
// it does not support.
func New(codec string, sampleRate int) (Decoder, error) {
	switch c := NormalizeCodecFrame(codec).Codec; c {
	case CodecOpus:
		o, err := NewOpus(sampleRate)
		if err != nil {
			return nil, err
		}
		return o, nil
	case CodecPCM8:
		return &PCM8{}, nil
	case CodecPCM16:
		return &PCM16{}, nil
	default:
		return nil, fmt.Errorf("%w: %q", ErrUnsupportedCodec, c)
	}
}

// PCM8 is the stateless pcm8 decoder.
type PCM8 struct{}

// Decode appends AppendPCM8(frame) to dst.
func (*PCM8) Decode(dst, frame []byte) ([]byte, error) { return AppendPCM8(dst, frame), nil }

// Close does nothing.
func (*PCM8) Close() error { return nil }

// PCM16 is the pass-through pcm16 decoder.
type PCM16 struct{}

// Decode appends frame to dst unchanged.
func (*PCM16) Decode(dst, frame []byte) ([]byte, error) { return AppendPCM16(dst, frame), nil }

// Close does nothing.
func (*PCM16) Close() error { return nil }
