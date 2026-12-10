package silero

// WindowFramer cuts one session's 16 kHz mono PCM16LE into model windows on a fixed grid from
// session sample 0, as SpeechClock.accept does: a byte left over from an odd-length chunk and
// samples short of a full window carry into the next call, and a window's samples are
// int16 / 32768 in float32, bit for bit numpy's `astype(np.float32) / 32768`.
//
// A framer belongs to one session and is not safe for concurrent use.
type WindowFramer struct {
	pending  [WindowSamples]float32
	npending int
	odd      byte
	hasOdd   bool
	windows  uint64
	seen     uint64
}

// Windows are the complete windows one Append produced.
type Windows struct {
	// FirstSample is the session sample index of the first window's first sample: the
	// LEP1 first_window_sample. It is a multiple of WindowSamples.
	FirstSample uint64
	// Samples holds Count() windows back to back.
	Samples []float32
}

// Count is the number of windows.
func (w Windows) Count() int { return len(w.Samples) / WindowSamples }

// Window returns window i.
func (w Windows) Window(i int) []float32 {
	return w.Samples[i*WindowSamples : (i+1)*WindowSamples]
}

// Append frames pcm, a chunk of the session's PCM16LE of any length, and returns the
// windows it completed. Their samples are appended to dst[:0], so a caller that passes the
// previous call's Samples back in allocates nothing once the buffer is large enough.
func (f *WindowFramer) Append(dst []float32, pcm []byte) Windows {
	out := Windows{FirstSample: f.windows * WindowSamples, Samples: dst[:0]}
	if len(pcm) == 0 {
		return out
	}
	if f.hasOdd {
		out.Samples = f.push(out.Samples, f.odd, pcm[0])
		f.hasOdd = false
		pcm = pcm[1:]
	}
	pairs := len(pcm) &^ 1
	for i := 0; i < pairs; i += 2 {
		out.Samples = f.push(out.Samples, pcm[i], pcm[i+1])
	}
	if pairs < len(pcm) {
		f.odd, f.hasOdd = pcm[pairs], true
	}
	return out
}

func (f *WindowFramer) push(dst []float32, lo, hi byte) []float32 {
	f.pending[f.npending] = float32(int16(lo)|int16(hi)<<8) / 32768
	f.npending++
	f.seen++
	if f.npending < WindowSamples {
		return dst
	}
	f.npending = 0
	f.windows++
	return append(dst, f.pending[:]...)
}

// SamplesSeen is the number of whole samples received, scored or not.
func (f *WindowFramer) SamplesSeen() uint64 {
	return f.seen
}

// PendingSamples is the number of samples waiting for the rest of their window.
func (f *WindowFramer) PendingSamples() int { return f.npending }
