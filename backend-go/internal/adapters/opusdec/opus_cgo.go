//go:build cgo && libopus

package opusdec

/*
#cgo pkg-config: opus
#include <opus.h>
*/
import "C"

import (
	"encoding/binary"
	"runtime"
)

// Opus is one session's libopus decoder: mono, at the session's sample rate, as Python's
// opuslib.Decoder(rate, 1). It owns a native decoder and a reused output buffer of
// DecodeCapacity(rate) samples, so no frame can produce more PCM than that.
type Opus struct {
	dec     *C.OpusDecoder
	pcm     []int16
	cleanup runtime.Cleanup
}

// NewOpus creates a decoder for one session. Close it when the session ends; an unreachable
// decoder that was never closed is freed by the garbage collector as a backstop only.
func NewOpus(sampleRate int) (*Opus, error) {
	var status C.int
	dec := C.opus_decoder_create(C.opus_int32(sampleRate), 1, &status)
	if status != C.OPUS_OK || dec == nil {
		return nil, &OpusError{Code: int(status)}
	}
	o := &Opus{dec: dec, pcm: make([]int16, DecodeCapacity(sampleRate))}
	o.cleanup = runtime.AddCleanup(o, destroy, dec)
	return o, nil
}

func destroy(dec *C.OpusDecoder) { C.opus_decoder_destroy(dec) }

// Decode appends the PCM16LE decoding of one Opus packet to dst. A packet libopus rejects
// returns *OpusError and leaves dst and the decoder state as they were.
func (o *Opus) Decode(dst, frame []byte) ([]byte, error) {
	if o.dec == nil {
		return dst, ErrClosed
	}
	// opuslib hands libopus a pointer and a length; an empty packet would ask for loss
	// concealment. Python never decodes a frame shorter than three bytes, and neither does
	// the edge, but the call stays the same so the outcome does too.
	var data *C.uchar
	if len(frame) > 0 {
		data = (*C.uchar)(&frame[0])
	}
	n := C.opus_decode(o.dec, data, C.opus_int32(len(frame)), (*C.opus_int16)(&o.pcm[0]), C.int(len(o.pcm)), 0)
	runtime.KeepAlive(frame)
	if n < 0 {
		return dst, &OpusError{Code: int(n)}
	}
	return binary.Append(dst, binary.LittleEndian, o.pcm[:n])
}

// Close frees the native decoder. Later calls to Decode return ErrClosed.
func (o *Opus) Close() error {
	if o.dec == nil {
		return nil
	}
	o.cleanup.Stop()
	C.opus_decoder_destroy(o.dec)
	o.dec = nil
	return nil
}

// Version is libopus's version string, which the parity fixtures record.
func Version() string { return C.GoString(C.opus_get_version_string()) }
