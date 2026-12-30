package speakerstore

import (
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"math"
	"net/http"

	"google.golang.org/api/googleapi"
)

// embeddingCache reads only the historical per-conversation cache.
func (s *Store) embeddingCache(ctx context.Context, uid, cid string) (map[string]clipVector, error) {
	gcs, err := s.EmbeddingStorage()
	if err != nil {
		return nil, err
	}
	response, err := gcs.Objects.Get(s.EmbeddingBucket, "audio/"+uid+"/"+cid+"/speaker-embeddings.v1.enc").Context(ctx).Download()
	if err != nil {
		if e, ok := errors.AsType[*googleapi.Error](err); ok && e.Code == http.StatusNotFound {
			return map[string]clipVector{}, nil
		}
		return nil, err
	}

	raw, err := io.ReadAll(io.LimitReader(response.Body, (64<<20)+1))
	if closeErr := response.Body.Close(); err != nil && closeErr != nil {
		err = errors.Join(err, closeErr)
	}
	if err != nil {
		return nil, err
	}
	if len(raw) > 64<<20 {
		return nil, errors.New("embedding cache too large")
	}
	var data []byte
	for len(raw) > 0 {
		part, n, openErr := s.Codec.OpenAudioChunk(uid, raw)
		if openErr != nil {
			return nil, openErr
		}
		data = append(data, part...)
		raw = raw[n:]
	}
	return decodeEvidence(data), nil
}

type clipVector struct {
	seconds float64
	unit    []float64
}

// A big-endian header length and JSON metadata precede a little-endian
// binary16 matrix. Reject inconsistent dimensions before allocating vectors.
func decodeEvidence(data []byte) map[string]clipVector {
	if len(data) < 4 {
		return nil
	}
	n := int(binary.BigEndian.Uint32(data))
	if n > len(data)-4 {
		return nil
	}
	var header struct {
		V         int       `json:"v"`
		IDs       []string  `json:"ids"`
		Durations []float64 `json:"durations"`
		Dim       int       `json:"dim"`
	}
	if json.Unmarshal(data[4:4+n], &header) != nil || header.V != 1 || len(header.IDs) == 0 {
		return nil
	}
	matrix := data[4+n:]
	if header.Dim <= 0 || len(matrix)%2 != 0 || len(matrix)/2/len(header.IDs) != header.Dim || len(matrix)/2%len(header.IDs) != 0 {
		return nil
	}
	result := make(map[string]clipVector)
	for i, id := range header.IDs[:min(len(header.IDs), len(header.Durations))] {
		v := make([]float64, header.Dim)
		for k := range v {
			bits := binary.LittleEndian.Uint16(matrix)
			matrix = matrix[2:]
			mantissa, exponent := int(bits&1023), int(bits>>10&31)
			if exponent == 31 {
				v[k] = math.NaN()
				continue
			}
			if exponent != 0 {
				mantissa += 1024
			}
			v[k] = math.Ldexp(float64(mantissa), max(exponent, 1)-25)
			if bits&0x8000 != 0 {
				v[k] = -v[k]
			}
		}
		result[id] = clipVector{header.Durations[i], normalize(v)}
	}
	return result
}

func normalize(v []float64) []float64 {
	var sum float64
	for _, x := range v {
		sum += x * x
	}
	if sum == 0 || math.IsNaN(sum) || math.IsInf(sum, 0) {
		return nil
	}
	n := math.Sqrt(sum)
	for i := range v {
		v[i] /= n
	}
	return v
}

func distance(a, b []float64) float64 {
	if len(a) != len(b) || len(a) == 0 {
		return math.Inf(1)
	}
	var dot float64
	for i := range a {
		dot += a[i] * b[i]
	}
	return 1 - dot
}
