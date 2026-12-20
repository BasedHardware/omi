package lep

import (
	"encoding/binary"
	"math"
)

// Decode parses one LEP1 AudioBatch. It accepts only a valid batch and reports the first
// fault in the contract's validation order as a *FormatError. Frame slices alias msg.
func Decode(msg []byte) (Batch, error) {
	if len(msg) < HeaderSize {
		return Batch{}, fault(FaultTruncated)
	}
	if string(msg[:4]) != magic {
		return Batch{}, fault(FaultBadMagic)
	}
	if msg[4] != typeAudioBatch {
		return Batch{}, fault(FaultUnknownType)
	}
	flags := msg[5]
	if flags&^knownFlags != 0 {
		return Batch{}, fault(FaultUnknownFlags)
	}
	if flags&flagTiny != 0 && flags&flagDecodeFailed != 0 {
		return Batch{}, fault(FaultFlagConflict)
	}
	b := Batch{
		Kind: kindOf(flags),
		Gap:  flags&flagGap != 0,
		Seq:  binary.LittleEndian.Uint32(msg[6:]),
		Rate: binary.LittleEndian.Uint32(msg[12:]),
	}
	n := int(binary.LittleEndian.Uint16(msg[10:]))
	vad := flags&flagVAD != 0
	if err := shape(b.Kind, b.Gap, vad, n, b.Rate); err != nil {
		return Batch{}, err
	}
	rest, err := b.frames(msg[HeaderSize:], n)
	if err != nil {
		return Batch{}, err
	}
	if vad {
		if rest, err = b.vad(rest); err != nil {
			return Batch{}, err
		}
	}
	if len(rest) != 0 {
		return Batch{}, fault(FaultTrailingBytes)
	}
	return b, nil
}

func kindOf(flags byte) Kind {
	switch {
	case flags&flagTiny != 0:
		return KindTiny
	case flags&flagDecodeFailed != 0:
		return KindDecodeFailed
	default:
		return KindAudio
	}
}

// frames reads the frame table and the raw, claim and PCM sections, and returns what follows.
func (b *Batch) frames(msg []byte, n int) ([]byte, error) {
	if len(msg) < n*FrameEntrySize {
		return nil, fault(FaultTruncated)
	}
	table, sections := msg[:n*FrameEntrySize], msg[n*FrameEntrySize:]
	var raws, claims, pcms int
	for i := range n {
		rawLen, pcmLen, claimLen := entryLengths(table[i*FrameEntrySize:])
		if !frameFits(b.Kind, rawLen, pcmLen) {
			return nil, fault(FaultLengthMismatch)
		}
		raws += rawLen
		claims += claimLen
		pcms += pcmLen
	}
	if len(sections) < raws+claims+pcms {
		return nil, fault(FaultTruncated)
	}
	raw, claim, pcm := sections[:raws], sections[raws:raws+claims], sections[raws+claims:raws+claims+pcms]
	b.Frames = make([]Frame, n)
	for i := range b.Frames {
		entry := table[i*FrameEntrySize:]
		rawLen, pcmLen, claimLen := entryLengths(entry)
		b.Frames[i] = Frame{
			RecvUnixNano: i64(entry),
			Raw:          raw[:rawLen:rawLen],
			Claim:        claim[:claimLen:claimLen],
			PCM:          pcm[:pcmLen:pcmLen],
		}
		raw, claim, pcm = raw[rawLen:], claim[claimLen:], pcm[pcmLen:]
	}
	return sections[raws+claims+pcms:], nil
}

func entryLengths(entry []byte) (rawLen, pcmLen, claimLen int) {
	return int(binary.LittleEndian.Uint16(entry[8:])), int(binary.LittleEndian.Uint32(entry[10:])),
		int(binary.LittleEndian.Uint16(entry[14:]))
}

// vad reads the VAD block and returns what follows.
func (b *Batch) vad(msg []byte) ([]byte, error) {
	if len(msg) < vadHeaderSize {
		return nil, fault(FaultTruncated)
	}
	nwin := int(binary.LittleEndian.Uint16(msg[8:]))
	if nwin == 0 {
		return nil, fault(FaultBadVAD)
	}
	probs := msg[vadHeaderSize:]
	if len(probs) < 4*nwin {
		return nil, fault(FaultTruncated)
	}
	b.VAD = VAD{FirstWindowSample: binary.LittleEndian.Uint64(msg), Probs: make([]float32, nwin)}
	for i := range b.VAD.Probs {
		p := math.Float32frombits(binary.LittleEndian.Uint32(probs[4*i:]))
		if !probabilityOK(p) {
			return nil, fault(FaultBadVAD)
		}
		b.VAD.Probs[i] = p
	}
	return probs[4*nwin:], nil
}

// i64 reads a little-endian two's complement int64.
func i64(b []byte) int64 {
	var v int64
	for i := 7; i >= 0; i-- {
		v = v<<8 | int64(b[i])
	}
	return v
}
