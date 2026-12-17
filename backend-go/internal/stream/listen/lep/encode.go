package lep

import (
	"encoding/binary"
	"math"
	"slices"
)

// Size returns the encoded length of a batch, or the fault that makes it unencodable.
func Size(b *Batch) (int, error) {
	if err := check(b); err != nil {
		return 0, err
	}
	return size(b), nil
}

// AppendBatch appends the encoded batch to dst and returns the extended slice. It refuses
// every batch Decode would refuse, plus FaultTooLarge for a length that does not fit its
// field, and on refusal returns dst unchanged. It grows dst at most once and does not
// allocate when dst has room, so a caller that reuses its buffer encodes without garbage.
func AppendBatch(dst []byte, b *Batch) ([]byte, error) {
	if err := check(b); err != nil {
		return dst, err
	}
	dst = slices.Grow(dst, size(b))
	flags := byte(0)
	switch b.Kind {
	case KindTiny:
		flags |= flagTiny
	case KindDecodeFailed:
		flags |= flagDecodeFailed
	case KindAudio:
	}
	if len(b.VAD.Probs) > 0 {
		flags |= flagVAD
	}
	if b.Gap {
		flags |= flagGap
	}
	dst = append(dst, magic...)
	dst = append(dst, typeAudioBatch, flags)
	dst = binary.LittleEndian.AppendUint32(dst, b.Seq)
	dst = binary.LittleEndian.AppendUint16(dst, u16(len(b.Frames)))
	dst = binary.LittleEndian.AppendUint32(dst, b.Rate)
	for i := range b.Frames {
		f := &b.Frames[i]
		dst = appendI64(dst, f.RecvUnixNano)
		dst = binary.LittleEndian.AppendUint16(dst, u16(len(f.Raw)))
		dst = binary.LittleEndian.AppendUint32(dst, u32(len(f.PCM)))
		dst = binary.LittleEndian.AppendUint16(dst, u16(len(f.Claim)))
	}
	for i := range b.Frames {
		dst = append(dst, b.Frames[i].Raw...)
	}
	for i := range b.Frames {
		dst = append(dst, b.Frames[i].Claim...)
	}
	for i := range b.Frames {
		dst = append(dst, b.Frames[i].PCM...)
	}
	if len(b.VAD.Probs) > 0 {
		dst = binary.LittleEndian.AppendUint64(dst, b.VAD.FirstWindowSample)
		dst = binary.LittleEndian.AppendUint16(dst, u16(len(b.VAD.Probs)))
		for _, p := range b.VAD.Probs {
			dst = binary.LittleEndian.AppendUint32(dst, math.Float32bits(p))
		}
	}
	return dst, nil
}

// check applies the decoder's rules, in its order, to a batch about to be encoded.
func check(b *Batch) error {
	if !slices.Contains(Kinds(), b.Kind) {
		return fault(FaultUnknownFlags)
	}
	if len(b.Frames) > MaxFrames || len(b.VAD.Probs) > math.MaxUint16 {
		return fault(FaultTooLarge)
	}
	if err := shape(b.Kind, b.Gap, len(b.VAD.Probs) > 0, len(b.Frames), b.Rate); err != nil {
		return err
	}
	for i := range b.Frames {
		f := &b.Frames[i]
		if len(f.Raw) > MaxFrameBytes || len(f.Claim) > MaxFrameBytes || int64(len(f.PCM)) > math.MaxUint32 {
			return fault(FaultTooLarge)
		}
		if !frameFits(b.Kind, len(f.Raw), len(f.PCM)) {
			return fault(FaultLengthMismatch)
		}
	}
	for _, p := range b.VAD.Probs {
		if !probabilityOK(p) {
			return fault(FaultBadVAD)
		}
	}
	return nil
}

func size(b *Batch) int {
	n := HeaderSize + FrameEntrySize*len(b.Frames)
	for i := range b.Frames {
		n += len(b.Frames[i].Raw) + len(b.Frames[i].Claim) + len(b.Frames[i].PCM)
	}
	if len(b.VAD.Probs) > 0 {
		n += vadHeaderSize + 4*len(b.VAD.Probs)
	}
	return n
}

// u16 and u32 narrow a length check has already bounded; the clamp is unreachable.
func u16(n int) uint16 {
	if n < 0 || n > math.MaxUint16 {
		return math.MaxUint16
	}
	return uint16(n)
}

func u32(n int) uint32 {
	if n < 0 || n > math.MaxUint32 {
		return math.MaxUint32
	}
	return uint32(n)
}

// appendI64 appends v little-endian in two's complement.
func appendI64(dst []byte, v int64) []byte {
	for shift := 0; shift < 64; shift += 8 {
		dst = append(dst, byte(v>>shift&0xff))
	}
	return dst
}
