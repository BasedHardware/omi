package batchconv

import (
	"bytes"
	"compress/zlib"
	"encoding/hex"
	"encoding/json"
	"io"
	"maps"
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

const (
	transcriptField  = "transcript_segments"
	manualField      = "manual_speaker_assignments"
	scoresField      = "speaker_match_scores"
	loopsField       = "open_loop_extractions"
	correctionsField = "user_corrections"
)

func protectedNames() []string {
	return []string{transcriptField, manualField, scoresField, loopsField, correctionsField}
}

// protect implements the inline storage formats of backend/database/conversations.py:250–266,428–565.
// Assignment planning supplies the logical rows and derived write metadata.
func (r *encoder) protect(fields, current map[string]any) ([]string, error) {
	level := value[string](fields, "data_protection_level")
	if level == "" {
		level = "enhanced"
	}
	if level != "enhanced" && level != "standard" {
		return nil, ErrPrivacy
	}
	if current["data_protection_level"] == "enhanced" {
		level = "enhanced"
		fields["data_protection_level"] = level
	}
	if err := rejectDottedProtection(fields); err != nil {
		return nil, err
	}
	if err := stampStorageMetadata(r.codec, r.owner, fields, current, r.now, r.summaryLane); err != nil {
		return nil, err
	}
	if segments, ok := fields[transcriptField].([]any); ok {
		if err := prepareSegments(r.codec, r.owner, segments, r.now, truthy(current["has_transcript_corrections"]), !r.sidecarsPerPart); err != nil {
			return nil, err
		}
	}
	quarantined := truthy(effectiveField(fields, current, quarantineField)) ||
		effectiveField(fields, current, "home_hidden_reason") == quarantineReason
	fields["home_list_visible"] = !truthy(effectiveField(fields, current, "recording")) &&
		!truthy(effectiveField(fields, current, "home_hidden")) &&
		!quarantined
	if err := carryRetainedLoops(r.codec, r.owner, level, fields, current); err != nil {
		return nil, err
	}
	for _, name := range protectedNames() {
		if err := sealField(r.codec, r.owner, level, name, fields); err != nil {
			return nil, err
		}
	}
	if _, ok := fields[scoresField]; !ok && current[scoresField] != nil && current["data_protection_level"] != level {
		return []string{scoresField}, nil
	}
	return nil, nil
}

func carryRetainedLoops(codec crypt.Codec, owner, level string, fields, current map[string]any) error {
	stored, ok := current[loopsField]
	if !ok || current["data_protection_level"] == level || (current["data_protection_level"] == nil && level == "standard") {
		return nil
	}
	if stored == nil {
		fields[loopsField] = nil
		return nil
	}
	logical, err := reveal(codec, owner, stored, truthy(current[loopsField+"_compressed"]))
	if err != nil {
		return err
	}
	fields[loopsField] = logical
	return nil
}

func sealField(codec crypt.Codec, owner, level, name string, fields map[string]any) error {
	raw, ok := fields[name]
	if !ok {
		return nil
	}
	if !validShape(name, raw) {
		return crypt.ErrUnreadable
	}
	flag := name + "_compressed"
	if name == manualField && !truthy(raw) {
		delete(fields, name)
		delete(fields, flag)
		return nil
	}
	if name == loopsField && !truthy(raw) {
		fields[name], fields[flag] = nil, nil
		return nil
	}
	encoded, err := sealJSON(codec, owner, level, raw)
	if err != nil {
		return err
	}
	fields[name] = encoded
	if name != scoresField {
		fields[flag] = true
	}
	return nil
}

func validShape(name string, raw any) bool {
	switch name {
	case manualField, loopsField:
		_, ok := raw.(map[string]any)
		return ok || (name == loopsField && raw == nil)
	case transcriptField, correctionsField, scoresField:
		_, ok := raw.([]any)
		return ok
	default:
		return false
	}
}

func rejectDottedProtection(fields map[string]any) error {
	for name := range fields {
		base, _, nested := strings.Cut(name, ".")
		if !nested {
			continue
		}
		if slices.Contains(protectedNames(), base) {
			return crypt.ErrUnreadable
		}
	}
	return nil
}

func sealJSON(codec crypt.Codec, owner, level string, raw any) (any, error) {
	plain, err := json.Marshal(raw)
	if err != nil {
		return nil, crypt.ErrUnreadable
	}
	var compressed bytes.Buffer
	writer := zlib.NewWriter(&compressed)
	_, writeErr := writer.Write(plain)
	if closeErr := writer.Close(); writeErr != nil || closeErr != nil {
		return nil, crypt.ErrUnreadable
	}
	if level == "enhanced" {
		return codec.Seal(owner, []byte(hex.EncodeToString(compressed.Bytes())))
	}
	return compressed.Bytes(), nil
}

func decode(codec crypt.Codec, owner string, row map[string]any) (map[string]any, error) {
	fields := maps.Clone(row)
	delete(fields, loopsField)
	delete(fields, loopsField+"_compressed")
	if truthy(fields["deleted"]) {
		for _, name := range protectedNames() {
			delete(fields, name)
		}
		return fields, nil
	}
	if fields[transcriptField] == nil {
		fields[transcriptField] = []any{}
	}
	for _, name := range []string{transcriptField, manualField, scoresField, correctionsField} {
		if err := unsealField(codec, owner, name, fields); err != nil {
			return nil, err
		}
	}
	return fields, nil
}

func unsealField(codec crypt.Codec, owner, name string, fields map[string]any) error {
	raw := fields[name]
	if raw == nil {
		delete(fields, name)
		return nil
	}
	parsed, err := reveal(codec, owner, raw, name == scoresField || truthy(fields[name+"_compressed"]))
	if err == nil && validShape(name, parsed) {
		fields[name] = parsed
		return nil
	}
	if name == scoresField {
		delete(fields, name)
		return nil
	}
	return crypt.ErrUnreadable
}

func reveal(codec crypt.Codec, owner string, raw any, compressed bool) (any, error) {
	switch stored := raw.(type) {
	case []any, map[string]any:
		return stored, nil
	case []byte:
		if compressed {
			return inflateJSON(stored)
		}
	case string:
		opened, err := codec.Open(owner, stored)
		if err != nil {
			return nil, err
		}
		if !compressed {
			return parseJSON(opened)
		}
		data, err := hex.DecodeString(string(opened))
		if err == nil {
			return inflateJSON(data)
		}
	}
	return nil, crypt.ErrUnreadable
}

// NoUserCorrections recognizes empty logical lists and their canonical
// compressed representation. Unknown or unreadable storage is not empty.
func NoUserCorrections(row map[string]any) bool {
	if row["has_transcript_corrections"] != nil && row["has_transcript_corrections"] != false {
		return false
	}
	value := row[correctionsField]
	if value == nil {
		return !truthy(row[correctionsField+"_compressed"])
	}
	if blob, ok := value.([]byte); ok && row[correctionsField+"_compressed"] == true {
		decoded, err := inflateJSON(blob)
		if err != nil {
			return false
		}
		value = decoded
	}
	list, ok := value.([]any)
	return ok && len(list) == 0
}

func inflateJSON(data []byte) (any, error) {
	const limit = 64 << 20
	reader, err := zlib.NewReader(bytes.NewReader(data))
	if err != nil {
		return nil, crypt.ErrUnreadable
	}
	raw, err := io.ReadAll(io.LimitReader(reader, limit+1))
	if closeErr := reader.Close(); err != nil || closeErr != nil || len(raw) > limit {
		return nil, crypt.ErrUnreadable
	}
	return parseJSON(raw)
}

func parseJSON(raw []byte) (any, error) {
	var value any
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	if !json.Valid(raw) || dec.Decode(&value) != nil {
		return nil, crypt.ErrUnreadable
	}
	return value, nil
}

// Encoding needs the protection level and quarantine metadata. Once encoded,
// keep identical scalars out of the update mask so each chunk doesn't rotate
// the owner's privacy token. Missing fields still need their first write.
func omitUnchangedAuthority(fields, stored map[string]any) {
	for _, key := range []string{"data_protection_level", "capture_time_trust", quarantineField, "home_hidden_reason", "is_locked"} {
		switch next := fields[key].(type) {
		case string, bool:
			if stored[key] == next {
				delete(fields, key)
			}
		}
	}
}
