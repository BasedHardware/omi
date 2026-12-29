package speakerstore

import (
	"encoding/json"
	"math"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
)

func storedVector(raw any) ([]float64, error) {
	if raw == nil {
		return nil, nil
	}
	var v []float64
	var flatten func(any) error
	flatten = func(item any) error {
		switch x := item.(type) {
		case []any:
			for _, val := range x {
				if err := flatten(val); err != nil {
					return err
				}
			}
		case string:
			n, e := strconv.ParseFloat(x, 64)
			if e != nil {
				return e
			}
			v = append(v, n)
		case int64, float64:
			v = append(v, number(x))
		case bool:
			if x {
				v = append(v, 1)
			} else {
				v = append(v, 0)
			}
		case nil:
			v = append(v, math.NaN())
		default:
			return speakers.ErrInvalidState
		}
		return nil
	}
	if err := flatten(raw); err != nil {
		return nil, err
	}
	return normalize(v), nil
}

func (s *Store) voiceprint(uid string, p, user fields, now time.Time) ([]float64, error) {
	voice, _, err := s.resolveVoiceprint(uid, p, user, now)
	return voice, err
}

// The bool distinguishes a usable enrollment from the legacy audio fallback.
func (s *Store) resolveVoiceprint(uid string, p, user fields, now time.Time) ([]float64, bool, error) {
	if truthy(p["speaker_auto_enroll_revoked"]) {
		return nil, false, nil
	}
	var legacy []float64
	if field[int64](p, "speech_samples_version") >= 3 && truthy(p["speech_samples"]) && truthy(p["speaker_embedding"]) {
		var err error
		legacy, err = storedVector(p["speaker_embedding"])
		if err != nil || legacy == nil {
			return nil, false, err
		}
	}
	if !s.DisableAutoEnroll && !truthy(p["is_dismissed"]) && retainsVoices(user) {
		enrolled := s.autoVector(uid, p, user, now)
		if enrolled != nil && (legacy == nil || distance(legacy, enrolled) <= .35) {
			return enrolled, true, nil
		}
	}
	return legacy, false, nil
}

func (s *Store) autoVector(uid string, p, user fields, now time.Time) []float64 {
	blob := field[string](p, "speaker_auto_enroll_pool")
	id := field[string](p, "id")
	if blob == "" || len(blob) > 128*1024 || fieldMap(user["speaker_auto_enroll_authority"])[id] != poolToken(blob) {
		return nil
	}
	data, err := s.Codec.OpenAAD(uid, blob, voiceAAD("speaker-auto-enroll", uid, id))
	if err != nil {
		return nil
	}
	return pooledVector(data, user, now, false)
}

func pooledVector(data []byte, user fields, now time.Time, recurringOnly bool) []float64 {
	var pool struct {
		State   string   `json:"state"`
		V       int      `json:"v"`
		Model   string   `json:"model"`
		Entries []fields `json:"entries"`
	}
	if json.Unmarshal(data, &pool) != nil || pool.V != 1 || pool.Model != "wespeaker-voxceleb-resnet34-LM:v2" || len(pool.Entries) > 5 {
		return nil
	}
	if recurringOnly && pool.State != "bound" && pool.State != "recurring" {
		return nil
	}
	count := 0
	sum := make([]float64, 256)
	for _, e := range pool.Entries {
		if e == nil {
			return nil
		}
		age := float64(now.UnixMicro())/1e6 - number(e["at"])
		if age < 0 || age > 90*86400 || !activeVector(e) {
			continue
		}
		v, vecErr := storedVector(e["vector"])
		if vecErr != nil {
			continue
		}
		count++
		weight := math.Exp2(-age / (30 * 86400))
		for i, x := range v {
			sum[i] += weight * x
		}
	}
	if recurringOnly && count < 2 {
		return nil
	}
	vector := normalize(sum)
	owner, ownerErr := storedVector(user["speaker_embedding"])
	if ownerErr != nil {
		return nil
	}
	if len(owner) != 256 || distance(owner, vector) <= .5 {
		return nil
	}
	return vector
}
