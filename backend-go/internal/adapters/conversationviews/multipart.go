package conversationviews

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"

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
func readMultipart(tx *docstore.Tx, owner, id string, manifest map[string]any) ([]any, error) {
	partIDs, ok := manifest["parts"].([]any)
	if manifest["format"] != multipartFormat || manifest["conversation_id"] != id ||
		manifest["body_codec"] != nil || !ok || len(partIDs) == 0 || len(partIDs) > maxParts {
		return nil, crypt.ErrUnreadable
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
		blob, err := checkedPart(tx, owner, id, key)
		if err != nil {
			return nil, err
		}
		if err := appendPart(&parts, &total, blob, limits[i]); err != nil {
			return nil, err
		}
	}
	tail, ok := manifest["tail"].([]byte)
	if !ok {
		return nil, crypt.ErrUnreadable
	}
	if err := appendPart(&parts, &total, tail, limits[len(partIDs)]); err != nil {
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

func appendPart(parts *[]any, total *int, blob []byte, limit int) error {
	if len(blob) == 0 || len(blob) > maxEncodedPart {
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
	if err := json.Unmarshal(data, &decoded); err != nil || decoded == nil {
		return crypt.ErrUnreadable
	}
	*parts = append(*parts, decoded...)
	*total += len(data)
	return nil
}

func checkedPart(tx *docstore.Tx, owner, id, key string) ([]byte, error) {
	ref, err := docstore.Doc("users", owner, "conversations", id, "transcript_parts", key)
	if err != nil {
		return nil, crypt.ErrUnreadable
	}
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
