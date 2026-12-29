package recordaudio

import "context"

// Walk delivers pinned, decoded PCM in capture order. Output is provisional
// until Read returns nil, including when a later object or Finish fails.
type Walk func(context.Context, string, string, func(float64, []byte) error) error

// Read emits ordered units and validates the final tail.
func Read(ctx context.Context, walk Walk, uid, id string, tail Tail, emit func(float64, []byte) error) error {
	a := assembler{emit: emit, strict: tail.StrictOverlap}
	if walk == nil || tail.RawGap {
		return ErrInvalid
	}
	if err := walk(ctx, uid, id, a.add); err != nil {
		return err
	}
	if a.previous == 0 || !tail.valid(a.end) {
		return ErrInvalid
	}
	return a.flush()
}
