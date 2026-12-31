package playbackworker

import (
	"context"
	"encoding/binary"
	"strconv"
	"strings"

	pb "github.com/BasedHardware/omi/backend-go/internal/playback"
)

// WalkRecord uses the playback inventory and custody manifests, but applies
// admission's stricter object checks before selecting any fragment.
func (s Chunks) WalkRecord(ctx context.Context, uid, id string, emit func(string, string, int64, int64, float64, []byte) error) error {
	items, err := s.inventory(ctx, uid, id)
	if err != nil {
		return err
	}
	if len(items) == 0 {
		return pb.ErrInvalid
	}
	for _, c := range items {
		if err := ctx.Err(); err != nil {
			return err
		}
		if c.obj.Generation <= 0 || c.obj.Metageneration <= 0 {
			return pb.ErrInvalid
		}
		data, err := s.payload(ctx, uid, c, pb.Limit)
		if err != nil {
			return err
		}
		pcm, err := s.recordPCM(ctx, c, data)
		if err != nil {
			return err
		}
		if err = emit(c.bucket, c.obj.Name, c.obj.Generation, c.obj.Metageneration, c.stamp, pcm); err != nil {
			return err
		}
	}
	return ctx.Err()
}

func matchesCount(raw string, n int) bool {
	if raw == "" || strings.EqualFold(raw, "unknown") {
		return true
	}
	count, err := strconv.ParseUint(raw, 10, 64)
	return err == nil && n >= 0 && count == uint64(n)
}

func validSequence(data []byte, expected string) bool {
	count := 0
	for len(data) > 0 {
		if len(data) < 4 {
			return false
		}
		n := int(binary.LittleEndian.Uint32(data))
		if n == 0 || n > 65536 || n > len(data)-4 {
			return false
		}
		data = data[4+n:]
		count++
	}
	return count > 0 && matchesCount(expected, count)
}

func (s Chunks) recordPCM(ctx context.Context, c chunk, data []byte) ([]byte, error) {
	m := c.obj.Metadata
	if digest, ok := m["sha256"]; (ok || c.raw) && checksum(data) != digest {
		return nil, pb.ErrInvalid
	}
	rate := pb.Rate
	var err error
	switch {
	case c.raw:
		rate, err = strconv.Atoi(m["sample_rate"])
		if err != nil || rate < 8000 || rate > 48000 || m["codec"] == "opus" && !validSequence(data, m["sequence_count"]) {
			return nil, pb.ErrInvalid
		}
		data, err = s.capture(ctx, data, c, rate)
	case c.frames != nil:
		if checksum(data) != m["pcm_sha256"] {
			return nil, pb.ErrInvalid
		}
		rate, err = strconv.Atoi(m["record_sample_rate"])
	case strings.HasSuffix(strings.TrimSuffix(c.obj.Name, ".enc"), ".opus"):
		data, err = s.decodeOpus(data)
	default:
		if v := m["v2_sample_rate"]; v != "" {
			rate, err = strconv.Atoi(v)
		}
	}
	if err != nil || rate < 8000 || rate > 48000 || len(data) == 0 || len(data)%2 != 0 {
		return nil, pb.ErrInvalid
	}
	if !c.raw && c.frames == nil && !matchesCount(m["v2_samples"], len(data)/2) {
		return nil, pb.ErrInvalid
	}
	pcm, err := resample(data, rate, rendition(len(data)/2, rate))
	if err != nil {
		return nil, err
	}
	return recordFragment(c, pcm)
}

func recordFragment(c chunk, pcm []byte) ([]byte, error) {
	if c.raw || c.frames != nil {
		if c.offset < 0 || c.count <= 0 || c.offset+c.count > len(pcm)/2 {
			return nil, pb.ErrInvalid
		}
		pcm = pcm[2*c.offset : 2*(c.offset+c.count)]
	}
	return pcm, nil
}
