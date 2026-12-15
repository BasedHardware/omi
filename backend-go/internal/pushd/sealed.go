package pushd

import (
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"math"
)

// SealedWindow is a Window whose frame checkpoints were checked against its PCM: pusher.py
// checks payload against frames only on the framed path (audio_outbox.py commit_pcm_window,
// framed=True), and pushd checks every window. It is the only window the custody writer
// commits. Its fields are unexported, so Seal is the only constructor, and it records the
// digests of the PCM and the frames it checked: Verify refuses a window whose PCM or frames
// changed after Seal (the slices alias the caller's) and the zero value.
type SealedWindow struct {
	w      Window
	pcm    [sha256.Size]byte
	frames [sha256.Size]byte
}

// Seal checks w's frames against its PCM and returns it sealed. The checks are
// commit_pcm_window's framed check and the structural half of validate_frames
// (audio_frame_table.py), plus three Python does not make because pushd's own buffer
// guarantees them: sequences run on from FirstSequence without a hole, and each frame's
// Bytes is twice its Samples.
//
//   - 1 to 4096 frames, each with a finite start and at least one sample;
//   - frame i has sequence FirstSequence+i;
//   - frame i starts at the byte where frame i-1 ended, the first at 0, and holds Bytes =
//     2*Samples bytes whose SHA-256 is its digest;
//   - the frames cover the PCM exactly.
//
// Not checked, as Python's unframed writer does not check them: the frames' wall-clock
// positions (validate_frames' overlap and gap_before rules). The buffer's gap_before is the
// session's timeline flag, which an arrival-clock window does not set for a wall-clock gap.
func Seal(w Window) (SealedWindow, error) {
	if err := checkFrames(w); err != nil {
		return SealedWindow{}, err
	}
	return SealedWindow{w: w, pcm: sha256.Sum256(w.PCM), frames: framesDigest(w.Frames)}, nil
}

// Verify refuses the zero SealedWindow and a window whose PCM or frames are not the ones
// Seal checked. The custody writer calls it before any storage call.
func (s SealedWindow) Verify() error {
	if err := s.w.Validate(); err != nil {
		return err
	}
	if sha256.Sum256(s.w.PCM) != s.pcm {
		return fmt.Errorf("%w: PCM changed after seal", ErrCustodyWindow)
	}
	if framesDigest(s.w.Frames) != s.frames {
		return fmt.Errorf("%w: frames changed after seal", ErrCustodyWindow)
	}
	return nil
}

// Window is the sealed window. Its PCM and Frames alias the sealed ones: a caller that
// changes them makes Verify refuse the window.
func (s SealedWindow) Window() Window { return s.w }

func checkFrames(w Window) error {
	if err := w.Validate(); err != nil {
		return err
	}
	if len(w.Frames) > maxCustodyFrames {
		return fmt.Errorf("%w: %d frames", ErrCustodyWindow, len(w.Frames))
	}
	offset := 0
	for i, f := range w.Frames {
		switch {
		case f.Sequence != w.FirstSequence+int64(i):
			return fmt.Errorf("%w: frame %d sequence", ErrCustodyWindow, i)
		case math.IsNaN(f.Start) || math.IsInf(f.Start, 0):
			return fmt.Errorf("%w: frame %d start", ErrCustodyWindow, i)
		case f.Samples <= 0 || f.Bytes != 2*f.Samples:
			return fmt.Errorf("%w: frame %d samples", ErrCustodyWindow, i)
		case f.ByteOffset != offset:
			return fmt.Errorf("%w: frame %d byte offset", ErrCustodyWindow, i)
		case f.Bytes > len(w.PCM)-offset:
			return fmt.Errorf("%w: frame %d past the PCM", ErrCustodyWindow, i)
		}
		digest := sha256.Sum256(w.PCM[offset : offset+f.Bytes])
		if hex.EncodeToString(digest[:]) != f.SHA256 {
			return fmt.Errorf("%w: frame %d digest", ErrCustodyWindow, i)
		}
		offset += f.Bytes
	}
	if offset != len(w.PCM) {
		return fmt.Errorf("%w: frames cover %d of %d PCM bytes", ErrCustodyWindow, offset, len(w.PCM))
	}
	return nil
}

// framesDigest is the SHA-256 of every field of every frame. %q quotes the digest string,
// so no two frame tables encode alike.
func framesDigest(frames []CustodyFrame) [sha256.Size]byte {
	var encoded []byte
	for _, f := range frames {
		encoded = fmt.Appendf(encoded, "%d,%d,%d,%x,%d,%t,%q;",
			f.Sequence, f.ByteOffset, f.Bytes, math.Float64bits(f.Start), f.Samples, f.GapBefore, f.SHA256)
	}
	return sha256.Sum256(encoded)
}
