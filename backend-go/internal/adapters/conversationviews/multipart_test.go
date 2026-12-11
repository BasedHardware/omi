package conversationviews

import (
	"bytes"
	"compress/zlib"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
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
	err := b.Store.FencedRead(t.Context(), call, ownerID, func(tx *docstore.Tx) error {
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
		parts, err := readMultipart(tx, ownerID, id, manifest)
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
	page, err := New(b.Store, crypt.New("")).List(t.Context(), call, conversations.Filter{IncludeDiscarded: true, Limit: 1})
	if err != nil || len(page.Rows) != 1 || len(page.Rows[0].Segments) != 2 || page.Rows[0].Segments[0].Text != "new part" || page.Rows[0].Segments[1].Text != "new tail" {
		t.Errorf("multipart list %+v %v", page, err)
	}
}
