package session

import (
	"encoding/binary"
	"encoding/json"
	"math"

	"github.com/BasedHardware/omi/backend-go/internal/session/rules"
)

// WALPCM accepts only the canonical 44-byte header produced by the phone
// sync decoder. Keep other valid WAVE layouts intact.
func WALPCM(wav []byte) []byte {
	le := binary.LittleEndian
	if len(wav) <= 44 || len(wav)%2 != 0 || string(wav[:4]) != "RIFF" || int(le.Uint32(wav[4:])) != len(wav)-8 ||
		string(wav[8:16]) != "WAVEfmt " || le.Uint32(wav[16:]) != 16 || le.Uint16(wav[20:]) != 1 || le.Uint16(wav[22:]) != 1 ||
		le.Uint32(wav[24:]) != rules.WALRate || le.Uint32(wav[28:]) != rules.WALRate*2 || le.Uint16(wav[32:]) != 2 ||
		le.Uint16(wav[34:]) != 16 || string(wav[36:40]) != "data" || int(le.Uint32(wav[40:])) != len(wav)-44 {
		return nil
	}
	return wav[44:]
}

// SliceWAL moves the capture clock and the vendor VAD intervals with the PCM.
func SliceWAL(in Audio, meta Metadata, span rules.WALRange) (Audio, error) {
	start, end := float64(span.Start)/rules.WALRate, float64(span.End)/rules.WALRate
	pcm := in.Bytes[44+2*span.Start : 44+2*span.End]
	n := len(pcm)
	if n <= 0 || n > math.MaxUint32-36 {
		return Audio{}, ErrWAVSize
	}
	size := uint32(n)
	wav := make([]byte, 44+len(pcm))
	copy(wav, in.Bytes[:44])
	copy(wav[44:], pcm)
	binary.LittleEndian.PutUint32(wav[4:], size+36)
	binary.LittleEndian.PutUint32(wav[40:], size)
	in.Bytes = wav
	in.CaptureStart += start
	in.Duration = float64(span.End-span.Start) / rules.WALRate
	if in.Route != GPU {
		spans := meta.VendorSpans
		meta.VendorSpans = nil
		for _, v := range spans {
			lo, hi := max(start, v.Start), min(end, v.End)
			if hi > lo {
				meta.VendorSpans = append(meta.VendorSpans, SpeechSpan{Start: lo - start, End: hi - start})
			}
		}
		meta.VendorSkip = len(meta.VendorSpans) == 0
		in.Silent = meta.VendorSkip
		raw, err := json.Marshal(meta)
		if err != nil {
			return Audio{}, err
		}
		in.Metadata = raw
	}
	return in, nil
}
