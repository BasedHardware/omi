package transcriptparts

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"maps"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const (
	// Python's speaker_grouping_storage limits, applied to each part as _protect_part does.
	maxSidecars       = 256
	maxSidecarPlain   = 64 << 10
	maxSidecarEncoded = 96 << 10
	shadowTTL         = 30 * 24 * time.Hour
	timingUnitField   = "timing_unit"
)

// groupingFields is GROUPING_INTERNAL_FIELDS without the sealed sidecar itself.
func groupingFields() []string {
	return []string{"provider_speaker", "speaker_grouping_shadow", "speaker_grouping_shadow_expires_at"}
}

// capSidecars applies speaker_grouping_storage's three capacity limits to one part, as
// _protect_part does: at most 256 sidecars, 96 KiB of sealed text, and 64 KiB of plaintext.
// Plaintext is what the seal holds, the JSON record batchconv's prepareSegments measures before
// sealing and Python's reveal_segments measures after opening; a timing unit has its own budget.
// Past any limit the part keeps no speaker sidecar. Python limits each part, never the whole
// conversation. Like _protect_part, which protects a deep copy, it leaves batch as it is and
// returns a copy without sidecars, so a part split for size is limited again from the original.
func capSidecars(codec crypt.Codec, owner string, batch []any) []any {
	count, encoded, plain := 0, 0, 0
	for _, item := range batch {
		segment := asSegment(item)
		sealed, isString := segment[groupingField].(string)
		if !isString {
			continue
		}
		count, encoded = count+1, encoded+len(sealed)
		if record, size, opened := openSidecar(codec, owner, sealed, segment["id"]); opened {
			if _, unit := record[timingUnitField]; !unit {
				plain += size
			}
		}
	}
	if count <= maxSidecars && encoded <= maxSidecarEncoded && plain <= maxSidecarPlain {
		return batch
	}
	capped := slices.Clone(batch)
	for i, item := range capped {
		if segment := asSegment(item); segment != nil {
			segment = maps.Clone(segment)
			delete(segment, groupingField)
			capped[i] = segment
		}
	}
	return capped
}

func asSegment(item any) map[string]any {
	if segment, ok := item.(map[string]any); ok {
		return segment
	}
	return nil
}

// fingerprint is Python's _fingerprint: an owner HMAC of
// json.dumps([codec, verified], sort_keys=True, separators=(',', ':')), where verified is the
// part as reveal_segments returns it. A part sealed again with a new nonce still matches, and
// so does a part the other language wrote.
func fingerprint(codec crypt.Codec, owner string, batch []any, now time.Time) (string, error) {
	verified, err := revealForPrint(codec, owner, batch, now)
	if err != nil {
		return "", err
	}
	encoded, err := EncodeJSON([]any{BodyCodec, verified})
	if err != nil {
		return "", err
	}
	mac, err := codec.OwnerMAC(owner, encoded)
	return hex.EncodeToString(mac), err
}

// revealForPrint is reveal_segments on a copy: plaintext grouping fields are dropped, each
// valid sidecar's values are restored, an expired shadow prediction is dropped, and timing
// units name their members' provider_speaker. A sidecar that does not open contributes
// nothing, as Python rejects it.
func revealForPrint(codec crypt.Codec, owner string, batch []any, now time.Time) ([]any, error) {
	out := make([]any, len(batch))
	members := map[string]any{}
	for i, item := range batch {
		segment, ok := item.(map[string]any)
		if !ok {
			return nil, ErrInvalid
		}
		out[i] = revealOne(codec, owner, maps.Clone(segment), now, members)
	}
	for _, item := range out {
		segment := asSegment(item)
		if id, ok := segment["id"].(string); ok {
			if provider, member := members[id]; member {
				segment["provider_speaker"] = maps.Clone(asSegment(provider))
			}
		}
	}
	return out, nil
}

// revealOne restores one segment's sidecar values in place, or records its timing unit.
func revealOne(codec crypt.Codec, owner string, segment map[string]any, now time.Time, members map[string]any) map[string]any {
	sealed, isString := segment[groupingField].(string)
	delete(segment, groupingField)
	for _, name := range groupingFields() {
		delete(segment, name)
	}
	record, _, valid := openSidecar(codec, owner, sealed, segment["id"])
	if !isString || !valid {
		return segment
	}
	if unit := asSegment(record[timingUnitField]); unit != nil {
		unitMembers(unit, members)
		return segment
	}
	values := asSegment(record["values"])
	if expires, ok := number(values["speaker_grouping_shadow_expires_at"]); !ok || !shadowLive(expires, now) {
		delete(values, "speaker_grouping_shadow")
		delete(values, "speaker_grouping_shadow_expires_at")
	}
	for _, name := range groupingFields() {
		if v, present := values[name]; present {
			segment[name] = v
		}
	}
	return segment
}

// openSidecar opens a sealed sidecar bound to segment id and reports its plaintext size.
func openSidecar(codec crypt.Codec, owner, sealed string, id any) (map[string]any, int, bool) {
	if sealed == "" || len(sealed) > maxSidecarEncoded {
		return nil, 0, false
	}
	plain, err := codec.Open(owner, sealed)
	if err != nil {
		return nil, 0, false
	}
	dec := json.NewDecoder(bytes.NewReader(plain))
	dec.UseNumber()
	var record map[string]any
	if dec.Decode(&record) != nil || record["id"] != id {
		return nil, 0, false
	}
	return record, len(plain), true
}

func unitMembers(unit map[string]any, members map[string]any) {
	for sid, label := range asSegment(unit["segments"]) {
		provider := maps.Clone(asSegment(label))
		if provider == nil {
			continue
		}
		provider["scope"], provider["timing_store"] = unit["scope"], unit["timing_store"]
		members[sid] = provider
	}
}

func shadowLive(expires float64, now time.Time) bool {
	at := float64(now.UnixMicro()) / 1e6
	return at < expires && expires <= at+shadowTTL.Seconds()
}

func number(v any) (float64, bool) {
	switch n := v.(type) {
	case json.Number:
		f, err := n.Float64()
		return f, err == nil
	case float64:
		return n, true
	case int64:
		return float64(n), true
	}
	return 0, false
}

// EncodeJSON preserves integer and floating-point types in transcript and
// assignment data. Python includes that distinction in evidence hashes.
func EncodeJSON(value any) ([]byte, error) {
	var b strings.Builder
	if err := pyJSON(&b, value); err != nil {
		return nil, err
	}
	return []byte(b.String()), nil
}

// pyJSON writes value as Python's json.dumps(value, sort_keys=True, separators=(',', ':'))
// does: ASCII-only strings, no HTML escaping, numbers as stored, floats as Python's repr.
func pyJSON(b *strings.Builder, value any) error {
	switch v := value.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case string:
		pyJSONString(b, v)
	case json.Number:
		b.WriteString(v.String())
	case int64:
		b.WriteString(strconv.FormatInt(v, 10))
	case int:
		b.WriteString(strconv.Itoa(v))
	case float64:
		return pyFloat(b, v)
	case []any:
		b.WriteByte('[')
		for i, item := range v {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := pyJSON(b, item); err != nil {
				return err
			}
		}
		b.WriteByte(']')
	case map[string]any:
		b.WriteByte('{')
		for i, key := range slices.Sorted(maps.Keys(v)) {
			if i > 0 {
				b.WriteByte(',')
			}
			pyJSONString(b, key)
			b.WriteByte(':')
			if err := pyJSON(b, v[key]); err != nil {
				return err
			}
		}
		b.WriteByte('}')
	default:
		return ErrInvalid
	}
	return nil
}

// pyFloat is float.__repr__: fixed notation for decimal exponents in [-4, 16), with ".0"
// on whole numbers, and exponent notation otherwise.
func pyFloat(b *strings.Builder, f float64) error {
	if math.IsNaN(f) || math.IsInf(f, 0) {
		return ErrInvalid
	}
	if f == 0 {
		b.WriteString(map[bool]string{false: "0.0", true: "-0.0"}[math.Signbit(f)])
		return nil
	}
	if exp := math.Floor(math.Log10(math.Abs(f))); exp < -4 || exp >= 16 {
		b.WriteString(strconv.FormatFloat(f, 'e', -1, 64))
		return nil
	}
	text := strconv.FormatFloat(f, 'f', -1, 64)
	if !strings.Contains(text, ".") {
		text += ".0"
	}
	b.WriteString(text)
	return nil
}
