package transcriptparts

import (
	"bytes"
	"encoding/json"

	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// ReadSegments opens a stored transcript inside the caller's fenced snapshot.
// The result is for projection only. Never write it back over the stored form.
func ReadSegments(tx *docstore.Tx, codec crypt.Codec, owner, cid string, fields map[string]any) ([]any, error) {
	return ReadTenantSegments(func(path []string, dst any) (bool, error) {
		ref, err := docstore.Doc("users", owner, path...)
		if err != nil {
			return false, err
		}
		return tx.Get(ref, dst)
	}, codec, owner, cid, fields)
}

// ReadTenantSegments uses the same relative paths as docstore.TenantReadTx.Get.
func ReadTenantSegments(get func([]string, any) (bool, error), codec crypt.Codec, owner, cid string, fields map[string]any) ([]any, error) {
	raw := fields["transcript_segments"]
	switch v := raw.(type) {
	case nil:
		return []any{}, nil
	case []any:
		return v, nil
	case map[string]any:
		return readManifest(get, codec, owner, cid, v)
	case []byte:
		raw = map[string]any{"base64": v}
	case string:
	default:
		return nil, ErrInvalid
	}
	data, err := json.Marshal(raw)
	if err != nil {
		return nil, err
	}
	lines, err := codec.Decode(owner, crypt.Transcript{Segments: data, Compressed: fields["transcript_segments_compressed"] == true})
	if err != nil {
		return nil, err
	}
	out := make([]any, len(lines))
	for i, line := range lines {
		d := json.NewDecoder(bytes.NewReader(line))
		d.UseNumber()
		if err := d.Decode(&out[i]); err != nil {
			return nil, ErrInvalid
		}
	}
	return out, nil
}

func readManifest(get func([]string, any) (bool, error), codec crypt.Codec, owner, cid string, v map[string]any) ([]any, error) {
	m, err := Parse(cid, v)
	if err != nil {
		return nil, err
	}
	blobs := make(map[string][]byte, len(m.parts))
	for _, key := range m.parts {
		var part struct {
			Blob []byte `firestore:"blob"`
		}
		found, err := get([]string{"conversations", cid, Collection, key}, &part)
		if err != nil {
			return nil, err
		}
		if !found || len(part.Blob) > maxPartBytes {
			return nil, ErrInvalid
		}
		blobs[key] = part.Blob
	}
	return m.Decode(codec, owner, blobs)
}
