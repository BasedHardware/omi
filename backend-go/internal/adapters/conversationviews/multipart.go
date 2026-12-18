package conversationviews

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"unicode/utf16"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const (
	multipartFormat      = "omi_transcript_parts_v1"
	maxParts             = 128
	maxEncodedPart       = 384 << 10
	maxDecodedPart       = 2 << 20
	maxDecodedTranscript = 16 << 20
)

// readMultipart opens the standard multipart form under the same snapshot as its
// parent. Each referenced blob must match its immutable content address.
func readMultipart(tx docstore.TenantReadTx, owner, id string, manifest map[string]any, codec crypt.Codec) ([]any, error) {
	partIDs, ok := manifest["parts"].([]any)
	if manifest["format"] != multipartFormat || manifest["conversation_id"] != id ||
		!ok || len(partIDs) == 0 || len(partIDs) > maxParts {
		return nil, crypt.ErrUnreadable
	}
	var aad []byte
	if kind := manifest["body_codec"]; kind != nil {
		if kind != "owner_encrypted_binary_v2" {
			return nil, crypt.ErrUnreadable
		}
		aad = multipartAAD(owner, id)
	}
	limits, err := partLimits(manifest["decoded_sizes"], len(partIDs)+1)
	if err != nil {
		return nil, err
	}
	parts := make([]any, 0)
	seen := make(map[string]bool, len(partIDs))
	total := 0
	for i, raw := range partIDs {
		key, isString := raw.(string)
		if !isString || len(key) != 2*sha256.Size || seen[key] {
			return nil, crypt.ErrUnreadable
		}
		if _, err := hex.DecodeString(key); err != nil {
			return nil, crypt.ErrUnreadable
		}
		seen[key] = true
		blob, err := checkedPart(tx, id, key)
		if err != nil {
			return nil, err
		}
		if err := appendPart(&parts, &total, blob, limits[i], codec, owner, aad); err != nil {
			return nil, err
		}
	}
	tail, ok := manifest["tail"].([]byte)
	if !ok || len(tail) > maxEncodedPart {
		return nil, crypt.ErrUnreadable
	}
	if err := appendPart(&parts, &total, tail, limits[len(partIDs)], codec, owner, aad); err != nil {
		return nil, err
	}
	return parts, nil
}

func partLimits(raw any, count int) ([]int, error) {
	limits := make([]int, count)
	if raw == nil {
		for i := range limits {
			limits[i] = maxDecodedPart
		}
		return limits, nil
	}
	values, ok := raw.([]any)
	if !ok || len(values) != count {
		return nil, crypt.ErrUnreadable
	}
	for i, value := range values {
		size, ok := value.(int64)
		if !ok || size < 1 || size > maxDecodedPart {
			return nil, crypt.ErrUnreadable
		}
		limits[i] = int(size)
	}
	return limits, nil
}

func appendPart(parts *[]any, total *int, blob []byte, limit int, codec crypt.Codec, owner string, aad []byte) error {
	atomic := len(blob) > maxEncodedPart
	if aad != nil {
		if len(blob) > 896<<10 {
			return crypt.ErrUnreadable
		}
		var err error
		blob, err = codec.OpenBinaryAAD(owner, blob, aad)
		if err != nil {
			return err
		}
	} else if len(blob) == 0 || len(blob) > maxEncodedPart {
		return crypt.ErrUnreadable
	}
	input := bytes.NewReader(blob)
	reader, err := zlib.NewReader(input)
	if err != nil {
		return crypt.ErrUnreadable
	}
	limit = min(limit, maxDecodedTranscript-*total)
	data, err := io.ReadAll(io.LimitReader(reader, int64(limit)+1))
	if closeErr := reader.Close(); err != nil || closeErr != nil || len(data) > limit || input.Len() != 0 {
		return crypt.ErrUnreadable
	}
	var decoded []any
	if err := json.Unmarshal(data, &decoded); err != nil || decoded == nil || (atomic && len(decoded) != 1) {
		return crypt.ErrUnreadable
	}
	if aad != nil {
		for _, item := range decoded {
			turn, ok := item.(map[string]any)
			if !ok {
				return crypt.ErrUnreadable
			}
			if _, present := turn["is_user"]; !present {
				turn["is_user"] = false
			}
		}
	}
	*parts = append(*parts, decoded...)
	*total += len(data)
	return nil
}

func checkedPart(tx docstore.TenantReadTx, id, key string) ([]byte, error) {
	ref := []string{"conversations", id, "transcript_parts", key}
	var row struct {
		Blob []byte `firestore:"blob"`
	}
	found, err := tx.Get(ref, &row)
	if err != nil {
		return nil, err
	}
	digest := sha256.Sum256(row.Blob)
	if !found || hex.EncodeToString(digest[:]) != key {
		return nil, crypt.ErrUnreadable
	}
	return row.Blob, nil
}

// Match json.dumps(..., separators=(',', ':')) including ASCII escaping.
func multipartAAD(owner, id string) []byte {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	_ = enc.Encode([]string{multipartFormat, "owner_encrypted_binary_v2", owner, id})
	var out bytes.Buffer
	for _, r := range string(bytes.TrimSuffix(buf.Bytes(), []byte{10})) {
		if r < 127 {
			out.WriteRune(r)
			continue
		}
		for _, unit := range utf16.Encode([]rune{r}) {
			fmt.Fprintf(&out, "\\u%04x", unit)
		}
	}
	return out.Bytes()
}
