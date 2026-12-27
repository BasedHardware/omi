package conversationviews

import (
	"bytes"
	"compress/zlib"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/storedcodec"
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
func readMultipart(tx docstore.TenantReadTx, owner, id string, manifest map[string]any, codec crypt.Codec) (readmodel.Transcript, error) {
	partIDs, ok := manifest["parts"].([]any)
	if manifest["format"] != multipartFormat || manifest["conversation_id"] != id ||
		!ok || len(partIDs) == 0 || len(partIDs) > maxParts {
		return readmodel.Transcript{}, crypt.ErrUnreadable
	}
	var aad []byte
	if kind := manifest["body_codec"]; kind != nil {
		if kind != "owner_encrypted_binary_v2" {
			return readmodel.Transcript{}, crypt.ErrUnreadable
		}
		aad = storedcodec.MultipartAAD(owner, id)
	}
	limits, err := partLimits(manifest["decoded_sizes"], len(partIDs)+1)
	if err != nil {
		return readmodel.Transcript{}, err
	}
	parts := make([]any, 0)
	ends := make([]int, 0, len(partIDs)+1)
	seen := make(map[string]bool, len(partIDs))
	total := 0
	for i, raw := range partIDs {
		key, isString := raw.(string)
		if !isString || len(key) != 2*sha256.Size || seen[key] {
			return readmodel.Transcript{}, crypt.ErrUnreadable
		}
		if _, err := hex.DecodeString(key); err != nil {
			return readmodel.Transcript{}, crypt.ErrUnreadable
		}
		seen[key] = true
		blob, err := checkedPart(tx, id, key)
		if err != nil {
			return readmodel.Transcript{}, err
		}
		if err := appendPart(&parts, &total, blob, limits[i], codec, owner, aad); err != nil {
			return readmodel.Transcript{}, err
		}
		ends = append(ends, len(parts))
	}
	tail, ok := manifest["tail"].([]byte)
	if !ok || len(tail) > maxEncodedPart {
		return readmodel.Transcript{}, crypt.ErrUnreadable
	}
	if err := appendPart(&parts, &total, tail, limits[len(partIDs)], codec, owner, aad); err != nil {
		return readmodel.Transcript{}, err
	}
	return readmodel.Transcript{Outcome: "ok", Form: "multipart", Segments: parts, PartEnds: append(ends, len(parts))}, nil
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
	decoded, err := partTurns(data, aad != nil)
	if err != nil || (atomic && len(decoded) != 1) {
		return crypt.ErrUnreadable
	}
	*parts = append(*parts, decoded...)
	*total += len(data)
	return nil
}

func partTurns(data []byte, encrypted bool) ([]any, error) {
	if !encrypted {
		var decoded []any
		if err := json.Unmarshal(data, &decoded); err != nil || decoded == nil {
			return nil, crypt.ErrUnreadable
		}
		return decoded, nil
	}
	// Keep integer speaker IDs as integers for manual assignment keys.
	raw, err := storedcodec.PartJSON(data)
	decoded, ok := raw.([]any)
	if err != nil || !ok {
		return nil, crypt.ErrUnreadable
	}
	return decoded, normalizeEncryptedTurns(decoded)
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

func normalizeEncryptedTurns(decoded []any) error {
	for _, item := range decoded {
		turn, ok := item.(map[string]any)
		if !ok {
			return crypt.ErrUnreadable
		}
		if _, present := turn["is_user"]; !present {
			turn["is_user"] = false
		}
	}
	return nil
}

// parts is the multipart pointer loader (transcript_multipart.Manifest.load_parts): each part's
// stored blob in manifest order, nil for a part that does not exist. Like Python it refuses
// before any read when the manifest holds more parts than the budget has left, then charges
// every part, misses included. Preserve read errors separately from invalid or missing data
// so a failed lookup cannot be mistaken for an unreadable row.
func (s *Store) parts(ctx context.Context, tx docstore.TenantReadTx, id string, b *readmodel.Budget, spent *error) func(map[string]any) ([]any, error) {
	return func(manifest map[string]any) ([]any, error) {
		var keys []any
		if list, isList := manifest["parts"].([]any); isList {
			keys = list
		}
		if len(keys) > b.MaxDocuments-b.Charged {
			*spent = readmodel.ErrBudgetExhausted
			return nil, *spent
		}
		b.Charged += len(keys)
		blobs := make([]any, 0, len(keys))
		for _, raw := range keys {
			key, ok := raw.(string)
			if !ok {
				return nil, storedcodec.ErrUndecodable
			}
			var part map[string]any
			found, err := tx.Get([]string{"conversations", id, "transcript_parts", key}, &part)
			if err != nil {
				*spent = err
				if s.list != nil && pastDeadline(ctx, err, s.list.clk, b) {
					*spent = readmodel.ErrBudgetExhausted
				}
				return nil, err
			}
			if !found {
				blobs = append(blobs, nil)
				continue
			}
			blobs = append(blobs, part["blob"])
		}
		return blobs, nil
	}
}
