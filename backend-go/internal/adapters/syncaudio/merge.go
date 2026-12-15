package syncaudio

import (
	"context"
	"encoding/binary"
	"math"
	"slices"
	"strconv"
	"strings"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
)

const rate = 16000

// Decoder decodes one private-cloud Opus container, including its original PCM length.
type Decoder interface {
	Decode(dst, packet []byte) ([]byte, error)
	Close() error
}

func (s *Player) decode(uid, name string, raw []byte) ([]byte, error) {
	if strings.HasSuffix(name, ".enc") {
		var plain []byte
		for len(raw) > 0 {
			chunk, n, err := s.Codec.OpenAudioChunk(uid, raw)
			if err != nil {
				return nil, synchttp.ErrDecodeFailed
			}
			plain = append(plain, chunk...)
			raw = raw[n:]
		}
		raw = plain
	}
	if strings.HasSuffix(strings.TrimSuffix(name, ".enc"), ".opus") {
		return s.decodeOpus(raw)
	}
	// align_pcm16_frames discards an interrupted final sample per blob.
	raw = raw[:len(raw)-len(raw)%2]
	if len(raw) == 0 {
		return nil, synchttp.ErrDecodeFailed
	}
	return raw, nil
}

func (s *Player) decodeOpus(raw []byte) (result []byte, err error) {
	if len(raw) < 8 || s.NewDecoder == nil {
		return nil, synchttp.ErrDecodeFailed
	}
	count, size := binary.LittleEndian.Uint32(raw), int(binary.LittleEndian.Uint32(raw[4:]))
	raw = raw[8:]
	decoder, err := s.NewDecoder(rate)
	if err != nil {
		return nil, synchttp.ErrUnavailable
	}
	defer func() {
		if closeErr := decoder.Close(); closeErr != nil {
			result, err = nil, synchttp.ErrDecodeFailed
		}
	}()
	var pcm []byte
	for range count {
		if len(raw) < 2 {
			return nil, synchttp.ErrDecodeFailed
		}
		n := int(binary.LittleEndian.Uint16(raw))
		raw = raw[2:]
		if n == 0 || n > len(raw) {
			return nil, synchttp.ErrDecodeFailed
		}
		pcm, err = decoder.Decode(pcm, raw[:n])
		if err != nil || len(pcm) > maxBytes {
			return nil, synchttp.ErrDecodeFailed
		}
		raw = raw[n:]
	}
	if len(raw) != 0 || len(pcm) == 0 || size%2 != 0 || size > len(pcm) {
		return nil, synchttp.ErrDecodeFailed
	}
	if size > 0 {
		pcm = pcm[:size]
	}
	return pcm, nil
}

type chunk struct {
	object             *gcs.Object
	bucket             string
	first, last, start float64
	span, batch        bool
	priority           int
}

func parseChunk(bucket, prefix string, obj *gcs.Object) (chunk, bool) {
	name, ok := strings.CutPrefix(obj.Name, prefix)
	if !ok || strings.Contains(name, "/") || obj.Generation <= 0 || obj.Size == 0 {
		return chunk{}, false
	}
	for i, ext := range []string{".batch.enc", ".batch.bin", ".opus.enc", ".enc", ".opus", ".bin"} {
		base, found := strings.CutSuffix(name, ext)
		if !found {
			continue
		}
		left, right, pair := strings.Cut(base, "-")
		first, err := strconv.ParseFloat(left, 64)
		if err != nil || !finite(first) || first < 0 || pair && i >= 2 {
			return chunk{}, false
		}
		part := chunk{object: obj, bucket: bucket, first: first, last: first, start: first, batch: i < 2, priority: i}
		if pair {
			part.last, err = strconv.ParseFloat(right, 64)
			if err != nil || !finite(part.last) || part.last < first {
				return chunk{}, false
			}
		}
		start, e := strconv.ParseFloat(obj.Metadata["v2_start"], 64)
		samples, se := strconv.Atoi(obj.Metadata["v2_samples"])
		if e == nil && se == nil && samples > 0 && finite(start) && obj.Metadata["v2_sample_rate"] == "16000" {
			part.span, part.start = true, start
		}
		return part, true
	}
	return chunk{}, false
}

func finite(v float64) bool { return !math.IsNaN(v) && !math.IsInf(v, 0) }

func (s *Player) inventory(ctx context.Context, prefix string) ([]chunk, error) {
	var chunks []chunk
	for _, bucket := range s.Sources {
		list := s.Objects.List(bucket).Prefix("chunks/" + prefix).MaxResults(1000)
		for page := 0; ; page++ {
			if page >= 10 {
				return nil, synchttp.ErrUnavailable
			}
			result, err := list.Context(ctx).Do()
			if err != nil {
				return nil, synchttp.ErrUnavailable
			}
			for _, obj := range result.Items {
				if part, ok := parseChunk(bucket, "chunks/"+prefix, obj); ok {
					chunks = append(chunks, part)
				}
			}
			if result.NextPageToken == "" {
				break
			}
			list.PageToken(result.NextPageToken)
		}
	}
	return chunks, nil
}

func number(value any) (float64, bool) {
	switch v := value.(type) {
	case float64:
		return v, finite(v)
	case int64:
		return float64(v), true
	default:
		return 0, false
	}
}

func selectChunk(chunks []chunk, t float64) (chunk, error) {
	rounded, err := strconv.ParseFloat(strconv.FormatFloat(t, 'f', 3, 64), 64)
	if err != nil {
		return chunk{}, synchttp.ErrUnavailable
	}
	var best chunk
	ambiguous := false
	for _, p := range chunks {
		match := p.first == t || p.span && p.start == t || p.batch && rounded >= p.first && rounded <= p.last
		if !match {
			continue
		}
		switch {
		case best.object == nil || p.priority < best.priority:
			best, ambiguous = p, false
		case p.priority == best.priority && p.object.Name != best.object.Name:
			ambiguous = true
		}
	}
	if ambiguous {
		return chunk{}, synchttp.ErrUnavailable
	}
	return best, nil
}

func choose(chunks []chunk, stamps []any) ([]chunk, error) {
	if len(stamps) == 0 || len(stamps) > 10000 {
		return nil, synchttp.ErrUnavailable
	}
	times := make([]float64, len(stamps))
	for i, stamp := range stamps {
		t, ok := number(stamp)
		if !ok || t < 0 {
			return nil, synchttp.ErrUnavailable
		}
		times[i] = t
	}
	slices.Sort(times)
	var selected []chunk
	seen := map[string]bool{}
	for _, t := range times {
		best, err := selectChunk(chunks, t)
		if err != nil {
			return nil, err
		}
		if best.object == nil {
			if len(chunks) == 0 || len(times) == 1 {
				return nil, errMissing
			}
			// Never publish a truncated cache when discovery missed a raw fragment.
			return nil, synchttp.ErrUnavailable
		}
		if best.batch && best.first != t && best.start != t && !seen[best.object.Name] {
			// Never expand an interior timestamp to the full batch.
			return nil, synchttp.ErrUnavailable
		}
		if !seen[best.object.Name] {
			selected = append(selected, best)
			seen[best.object.Name] = true
		}
	}
	return selected, nil
}

// appendPCM mirrors the two clocks of download_audio_chunks_and_merge.
// Only an authoritative span permits trimming overlap, with a 1ms tolerance.
func appendPCM(dst, data []byte, cursor, start float64, spans bool) ([]byte, float64, error) {
	gap := start - cursor
	if !finite(gap) || math.Abs(gap) > maxBytes/(rate*2) {
		return nil, 0, synchttp.ErrUnavailable
	}
	if spans && start+0.001 <= cursor {
		trim := int(-gap*rate) * 2
		if trim >= len(data) {
			return dst, cursor, nil
		}
		data, start = data[trim:], cursor
	} else if gap > 0 && (!spans || start > cursor+0.001) {
		n := int(gap*rate) * 2
		if len(dst)+n+len(data) > maxBytes {
			return nil, 0, synchttp.ErrUnavailable
		}
		dst = append(dst, make([]byte, n)...)
	}
	if len(dst)+len(data) > maxBytes {
		return nil, 0, synchttp.ErrUnavailable
	}
	return append(dst, data...), start + float64(len(data))/(rate*2), nil
}

func (s *Player) merge(ctx context.Context, uid, prefix string, file map[string]any) ([]byte, error) {
	chunks, err := s.inventory(ctx, prefix)
	if err != nil {
		return nil, err
	}
	stamps, ok := file["chunk_timestamps"].([]any)
	if !ok {
		return nil, synchttp.ErrUnavailable
	}
	parts, err := choose(chunks, stamps)
	if err != nil && file["source_fingerprint"] != nil {
		return nil, synchttp.ErrUnavailable
	}
	if err != nil {
		return nil, err
	}
	expected, valid := file["source_fingerprint"].(string)
	if file["source_fingerprint"] != nil && (!valid || expected == "" || !sourceMatches(parts, s.Sources[0], expected)) {
		return nil, synchttp.ErrUnavailable
	}
	pcm, err := s.render(ctx, uid, parts)
	if err != nil || expected == "" {
		return pcm, err
	}
	latest, err := s.inventory(ctx, prefix)
	if err != nil {
		return nil, err
	}
	current, err := choose(latest, stamps)
	if err != nil || !sourceMatches(current, s.Sources[0], expected) {
		return nil, synchttp.ErrUnavailable
	}
	return pcm, nil
}

func supported(part chunk) bool {
	m := part.object.Metadata
	if _, framed := m["framed_receipt"]; framed {
		return false
	}
	if sr := m["record_sample_rate"]; sr != "" && sr != "16000" {
		return false
	}
	return part.span || m["v2_start"] == "" && m["v2_samples"] == "" && m["v2_sample_rate"] == ""
}

func (s *Player) render(ctx context.Context, uid string, parts []chunk) ([]byte, error) {
	var err error
	spans := !slices.ContainsFunc(parts, func(p chunk) bool { return !p.span })
	var pcm []byte
	var cursor float64
	for _, part := range parts {
		if !supported(part) || part.object.Size > maxBytes {
			return nil, synchttp.ErrUnavailable
		}
		data, readErr := s.read(ctx, part.bucket, part.object, 0, int(part.object.Size), false)
		if readErr != nil {
			return nil, readErr
		}
		data, err = s.decode(uid, part.object.Name, data)
		if err != nil {
			return nil, err
		}
		start := part.first
		if spans {
			start = part.start
		}
		if len(pcm) == 0 {
			cursor = start
		}
		pcm, cursor, err = appendPCM(pcm, data, cursor, start, spans)
		if err != nil {
			return nil, err
		}
	}
	return pcm, nil
}

func wav(pcm []byte) []byte {
	size := len(pcm)
	if size < 0 || size > maxBytes {
		return nil
	}
	header := []byte("RIFF0000WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00\x80\x3e\x00\x00\x00\x7d\x00\x00\x02\x00\x10\x00data0000")
	binary.LittleEndian.PutUint32(header[4:], uint32(size)+36)
	binary.LittleEndian.PutUint32(header[40:], uint32(size))
	return append(header, pcm...)
}
