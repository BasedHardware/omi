package gpufeed

import (
	"encoding/binary"
	"errors"
)

// PCM accepts raw PCM16 or a canonical uncompressed WAV. A declared WAV
// never falls back to raw bytes, even if its length happens to match.
func PCM(body []byte, samples int, wav bool) ([]byte, error) {
	le := binary.LittleEndian
	if wav {
		if len(body) < 44 || string(body[:4]) != "RIFF" || int(le.Uint32(body[4:])) != len(body)-8 ||
			string(body[8:16]) != "WAVEfmt " || le.Uint32(body[16:]) != 16 || le.Uint16(body[20:]) != 1 ||
			le.Uint16(body[22:]) != 1 || le.Uint32(body[24:]) != 16000 || le.Uint32(body[28:]) != BytesPerSecond ||
			le.Uint16(body[32:]) != 2 || le.Uint16(body[34:]) != 16 || string(body[36:40]) != "data" ||
			int(le.Uint32(body[40:])) != len(body)-44 {
			return nil, errors.New("invalid PCM16 WAV")
		}
		body = body[44:]
	}
	if samples <= 0 || 2*samples != len(body) {
		return nil, errors.New("PCM sample mismatch")
	}
	return body, nil
}
