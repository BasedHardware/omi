package conversationviews

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func multipartBlob(t *testing.T, text string) []byte {
	t.Helper()
	var buf bytes.Buffer
	writer := zlib.NewWriter(&buf)
	err := json.NewEncoder(writer).Encode([]map[string]any{{
		"id": text, "text": text, "start": 0, "end": 1, "is_user": true,
	}})
	if err != nil {
		t.Fatal(err)
	}
	if err := writer.Close(); err != nil {
		t.Fatal(err)
	}
	return buf.Bytes()
}

func TestMultipartParentAndRetiredPartUseSameSnapshot(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	const id = "multipart"
	call := apitest.CallForTest(t, ownerID)
	card := b.Raw.Doc("users/" + ownerID + "/conversations/" + id)
	seedRevision := func(part, tail string) string {
		t.Helper()
		blob := multipartBlob(t, part)
		digest := sha256.Sum256(blob)
		key := hex.EncodeToString(digest[:])
		if _, err := card.Collection("transcript_parts").Doc(key).Set(t.Context(), map[string]any{"blob": blob}); err != nil {
			t.Fatal(err)
		}
		seedDetail(t, b, id, map[string]any{"data_protection_level": "standard", "transcript_segments": map[string]any{
			"format": multipartFormat, "conversation_id": id, "parts": []string{key}, "tail": multipartBlob(t, tail),
		}})
		return key
	}
	oldKey := seedRevision("old part", "old tail")
	err := b.Store.ReadTenant(t.Context(), call, func(tx docstore.TenantReadTx) error {
		row, _, err := readOwnerRow(tx, ownerID, id)
		if err != nil {
			return err
		}
		seedRevision("new part", "new tail")
		if _, deleteErr := card.Collection("transcript_parts").Doc(oldKey).Delete(t.Context()); deleteErr != nil {
			return deleteErr
		}
		manifest, ok := row.Transcript.(map[string]any)
		if !ok {
			t.Fatalf("invalid fixture manifest %T", row.Transcript)
		}
		transcript, err := readMultipart(tx, ownerID, id, manifest, crypt.New(""))
		parts := transcript.Segments
		if err != nil {
			return err
		}
		if len(parts) != 2 {
			t.Fatalf("in-flight read returned %d parts", len(parts))
		}
		first, firstOK := parts[0].(map[string]any)
		tail, tailOK := parts[1].(map[string]any)
		if !firstOK || !tailOK || first["text"] != "old part" || tail["text"] != "old tail" {
			t.Errorf("in-flight read mixed revisions: %v", parts)
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	got, err := New(b.Store, crypt.New("")).ReadDetail(t.Context(), call, id, true)
	if err != nil || len(got.Segments) != 2 || got.Segments[0].Text != "new part" || got.Segments[1].Text != "new tail" {
		t.Fatalf("subsequent read = %+v, %v", got.Segments, err)
	}
}

// Python AESGCM + zlib fixtures, with separate deterministic test nonces.
// The atomic turn has no is_user annotation and the inline tail is empty.
func TestCompactOwnerDetail(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	const id = "compact"
	call := apitest.CallForTest(t, ownerID)
	part, err := hex.DecodeString("010101010101010101010101e20c2a0c56e2fc6616bcb7bfd1d03c75d19a665295b60a4a24f3de4748e09e6645e0e85f733ad68dd49d86488e3b28eaa8acd23aec34ae2702e32046df1c")
	if err != nil {
		t.Fatal(err)
	}
	tail, err := hex.DecodeString("020202020202020202020202788b603bd631ce8b8223df5cf6e5b50387ed74f7448dcdf33576")
	if err != nil {
		t.Fatal(err)
	}
	digest := sha256.Sum256(part)
	key := hex.EncodeToString(digest[:])
	card := b.Raw.Doc("users/" + ownerID + "/conversations/" + id)
	if _, err = card.Collection("transcript_parts").Doc(key).Set(t.Context(), map[string]any{"blob": part}); err != nil {
		t.Fatal(err)
	}
	seedDetail(t, b, id, map[string]any{"data_protection_level": "standard", "transcript_segments": map[string]any{
		"format": multipartFormat, "body_codec": "owner_encrypted_binary_v2", "conversation_id": id, "parts": []string{key}, "tail": tail,
	}})
	got, err := New(b.Store, crypt.New(strings.Repeat("0", 32))).ReadDetail(t.Context(), call, id, true)
	if err != nil || len(got.Segments) != 1 || got.Segments[0].Text != "fixture" || got.Segments[0].IsUser {
		t.Fatal("compact owner detail mismatch")
	}
	if _, err := New(b.Store, crypt.New(strings.Repeat("1", 32))).ReadDetail(t.Context(), call, id, true); !errors.Is(err, crypt.ErrUnreadable) {
		t.Fatal("wrong key accepted")
	}
}
