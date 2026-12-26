package playback

import (
	"bytes"
	"testing"
	"time"
)

// Sixteen distinct PCM blocks let us compare the rendered samples directly
// with a bitmap of the blocks each conversation still claims.
func FuzzPlaybackClaims(f *testing.F) {
	f.Add([]byte{0, 1, 2, 3, 0, 0x67, 0xc3, 1})
	f.Add([]byte{0xff, 0x07, 2, 1, 0x43, 0, 2, 0})
	f.Fuzz(func(t *testing.T, trace []byte) {
		if len(trace) == 0 || len(trace) > 32 {
			return
		}
		t.Logf("seed=%x", trace)
		const block = Rate * 2 / 16
		const tick = time.Second / 16
		start := time.Unix(1, 0)
		var pcm []byte
		for i := range 16 {
			pcm = append(pcm, bytes.Repeat([]byte{byte(i + 1)}, block)...)
		}
		ids := []string{"a", "b", "c"}
		live := []bool{true, true, true}
		var cut [16]bool
		var spans []any
		for _, op := range trace {
			if who := op % 4; who < 3 {
				live[who] = !live[who]
			} else {
				left := int(op >> 4)
				right := min(16, left+1+int((op>>2)&3))
				spans = append(spans, Doc{"start": start.Add(time.Duration(left) * tick), "end": start.Add(time.Duration(right) * tick)})
				for i := left; i < right; i++ {
					cut[i] = true
				}
			}
			var claims []any
			for i, id := range ids {
				if live[i] {
					claims = append(claims, Doc{"conversation_id": id})
				}
			}
			source := Doc{"id": "file", "chunk_timestamps": []any{1.0}}
			recordings := map[string]Doc{"r": {"recording": true, "claims": claims, "deleted_spans": spans, "audio_files": []any{source}}}
			for i, id := range ids {
				left := i * 4
				owner := Doc{"started_at": start, "audio_files": []any{Doc{"id": "file", "recording_id": "r"}},
					"recording_pieces": []any{Doc{"recording_id": "r", "audio_file_id": "file", "start": float64(left) / 16, "end": float64(left+8) / 16}}}
				plan, err := Snapshot(id, owner, recordings)
				if err != nil {
					t.Fatal(err)
				}
				var got Timeline
				for _, part := range plan.Parts {
					if err := got.Append(part, pcm); err != nil {
						t.Fatal(err)
					}
				}
				var want []byte
				for j := left; j < left+8; j++ {
					if live[i] && !cut[j] {
						want = append(want, pcm[j*block:(j+1)*block]...)
					}
				}
				if !bytes.Equal(got.PCM, want) {
					t.Fatalf("%s after %02x: got %d bytes, want %d", id, op, len(got.PCM), len(want))
				}
			}
		}
	})
}
