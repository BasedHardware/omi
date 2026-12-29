package speakerstore

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"math"
	"slices"
	"time"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/api/speakers"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const recurring = "speaker_recurring_voices"

func poolToken(blob string) string {
	h := sha256.Sum256([]byte(blob))
	return hex.EncodeToString(h[:])
}

type recurringProfile struct {
	ref     docstore.Ref
	payload []byte
	aad     []byte
	expires time.Time
}

func (s *Store) recurringProfile(tx *docstore.Tx, uid, id, voice string, token any, keep bool) (recurringProfile, error) {
	ref, err := docstore.Doc("users", uid, recurring, voice)
	r := recurringProfile{ref: ref}
	if err != nil || !keep {
		return r, err
	}
	var row fields
	if _, err = tx.Get(ref, &row); err != nil {
		return r, err
	}
	blob := field[string](row, "sealed")
	if blob == "" || len(blob) > 128*1024 || poolToken(blob) != token {
		return r, nil
	}
	r.aad = voiceAAD("speaker-recurring-voice", uid, voice)
	data, openErr := s.Codec.OpenAAD(uid, blob, r.aad)
	if openErr == nil {
		if expiry, valid := retainedProfile(data, id); valid {
			r.payload, r.expires = data, expiry
		}
	}
	return r, nil
}

// Keep the original JSON payload for retained profiles. Their expiry is
// determined by the earliest remaining contribution, even on a retry.
func retainedProfile(data []byte, id string) (time.Time, bool) {
	var profile fields
	if json.Unmarshal(data, &profile) != nil || profile["v"] != float64(1) || profile["model"] != "wespeaker-voxceleb-resnet34-LM:v2" || profile["bound_person_id"] == id {
		return time.Time{}, false
	}
	state := field[string](profile, "state")
	entries := field[[]any](profile, "entries")
	if !slices.Contains([]string{"candidate", "recurring", "bound", "rejected"}, state) || len(entries) < 1 || len(entries) > 5 {
		return time.Time{}, false
	}
	earliest := math.Inf(1)
	seen := map[string]bool{}
	for _, raw := range entries {
		entry := fieldMap(raw)
		cid, ok := entry["conversation_id"].(string)
		stamp, numeric := entry["at"].(float64)
		if !ok || !numeric || seen[cid] || !activeVector(entry) {
			return time.Time{}, false
		}
		seen[cid] = true
		earliest = min(earliest, stamp)
	}
	days := 90
	if state == "candidate" {
		days = 30
	}
	return time.UnixMicro(int64(math.RoundToEven((earliest + float64(days*86400)) * 1e6))).UTC(), true
}

func (s *Store) revokeRecurring(tx *docstore.Tx, uid, id string, user, patch fields) error {
	index := fieldMap(user[recurring])
	if len(index) > 25 || index == nil && truthy(user[recurring]) {
		return speakers.ErrInvalidState
	}
	if len(index) == 0 {
		return nil
	}
	keep := retainsVoices(user)
	profiles := map[string]recurringProfile{}
	for voice, token := range index {
		profile, err := s.recurringProfile(tx, uid, id, voice, token, keep)
		if err != nil {
			return err
		}
		profiles[voice] = profile
	}
	next := fields{}
	for voice, profile := range profiles {
		if profile.payload == nil {
			if err := tx.Delete(profile.ref); err != nil {
				return err
			}
			continue
		}
		sealed, err := s.Codec.SealBinaryAAD(uid, profile.payload, profile.aad)
		if err != nil {
			return err
		}
		blob := base64.StdEncoding.EncodeToString(sealed)
		if err = tx.Set(profile.ref, fields{"sealed": blob, "expires_at": profile.expires}); err != nil {
			return err
		}
		next[voice] = poolToken(blob)
	}
	patch[recurring] = next
	if len(next) == 0 {
		patch[recurring] = nil
		patch["speaker_recurring_revoked_links"] = true
	}
	return nil
}

func retainsVoices(user fields) bool {
	for _, k := range []string{"private_cloud_sync_enabled", "save_other_voice_profiles"} {
		if v, present := user[k]; present && v != true {
			return false
		}
	}
	return true
}

// Python binds sealed voices to compact, ASCII-escaped JSON, including
// surrogate pairs for code points outside the basic multilingual plane.
func voiceAAD(domain, uid, id string) []byte {
	b := []byte(`["` + domain + `",1,`)
	for i, value := range []string{uid, id} {
		if i != 0 {
			b = append(b, ',')
		}
		b = append(b, '"')
		for _, r := range value {
			switch {
			case r == '"' || r == '\\':
				b = append(b, '\\', byte(r))
			case r >= ' ' && r <= '~':
				b = append(b, byte(r))
			case r > 0xffff:
				hi, lo := utf16.EncodeRune(r)
				b = fmt.Appendf(b, `\u%04x\u%04x`, hi, lo)
			case r == '\n' || r == '\r' || r == '\t' || r == '\b' || r == '\f':
				short := map[rune]byte{'\n': 'n', '\r': 'r', '\t': 't', '\b': 'b', '\f': 'f'}
				b = append(b, '\\', short[r])
			default:
				b = fmt.Appendf(b, `\u%04x`, r)
			}
		}
		b = append(b, '"')
	}
	return append(b, ']')
}
