package conversationviews

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"

	"google.golang.org/api/option"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

type shareIndexStub string

func (s shareIndexStub) Get(_ context.Context, key string) (string, bool, error) {
	return string(s), key == "memories-visibility:note", nil
}

func TestSharedIndexCannotKeepARevokedShareVisible(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New("")).WithMedia(shareIndexStub(ownerID), nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	seedDetail(t, b, "note", map[string]any{"visibility": "public"})
	if _, err := store.Shared(t.Context(), call, "note"); err != nil {
		t.Fatal(err)
	}
	seedDetail(t, b, "note", map[string]any{"visibility": "private"})
	if row, err := store.Shared(t.Context(), call, "note"); row.ID != "" || !errors.Is(err, conversations.ErrPrivate) {
		t.Fatalf("revoked share returned an unexpected result: %+v, %v", row, err)
	}
}

func TestMediaOfAnEarlyRecording(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New("")).WithMedia(shareIndexStub(ownerID), nil)
	call := apitest.CallForTest(t, ownerID)
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	for key, value := range map[string]any{"pre_pairing_quarantined": true, "home_hidden_reason": "pre_account_untrusted_capture"} {
		seedDetail(t, b, "note", map[string]any{"visibility": "shared", key: value})
		if rows, err := store.Photos(t.Context(), call, conversations.DetailRead{ID: "note"}); len(rows) != 0 || !errors.Is(err, ErrMissing) {
			t.Errorf("%s photos: %v", key, err)
		}
		if rows, err := store.Transcripts(t.Context(), call, conversations.DetailRead{ID: "note"}); len(rows) != 0 || !errors.Is(err, ErrMissing) {
			t.Errorf("%s transcripts: %v", key, err)
		}
		if found, err := store.Recording(t.Context(), call, "note"); found || !errors.Is(err, ErrMissing) {
			t.Errorf("%s recording: %v", key, err)
		}
		if row, err := store.Shared(t.Context(), public, "note"); row.ID != "" || !errors.Is(err, conversations.ErrPrivate) {
			t.Errorf("%s shared: %v", key, err)
		}
	}
}

func TestRecordingMetadataPath(t *testing.T) {
	t.Parallel()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet || r.URL.Path != "/b/fixture/o/owner/note.wav" || r.URL.Query().Get("fields") != "name" {
			t.Errorf("unexpected metadata request %s %s", r.Method, r.URL)
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, err := w.Write([]byte(`{"name":"owner/note.wav"}`))
		if err != nil {
			t.Error(err)
		}
	}))
	defer server.Close()
	service, err := storage.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithoutAuthentication())
	if err != nil {
		t.Fatal(err)
	}
	bucket := RecordingBucket{Storage: service, Bucket: "fixture"}
	if ok, err := bucket.Exists(t.Context(), "owner", "note"); err != nil || !ok {
		t.Errorf("exists %t %v", ok, err)
	}
}

func TestPhotoProtection(t *testing.T) {
	t.Parallel()
	fields := map[string]any{"created_at": "2026-01-01T00:00:00Z", "data_protection_level": "standard"}
	if _, err := decodePhoto(fields); err != nil {
		t.Fatal(err)
	}
	fields["data_protection_level"] = "enhanced"
	if _, err := decodePhoto(fields); !errors.Is(err, ErrUnsupported) {
		t.Errorf("protected photo: %v", err)
	}
}

func TestSharedUnreadableInline(t *testing.T) {
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New("")).WithMedia(shareIndexStub(ownerID), nil)
	call := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	for _, fields := range []map[string]any{
		{"data_protection_level": "enhanced", "transcript_segments": "bm90IGNpcGhlcnRleHQgYXQgYWxsIGJ1dCBsb25nIGVub3VnaA=="},
		{"transcript_segments_compressed": true, "transcript_segments": []byte("not zlib")},
	} {
		fields["visibility"] = "shared"
		seedDetail(t, b, "note", fields)
		if row, err := store.Shared(t.Context(), call, "note"); !errors.Is(err, ErrUnsupported) || row.ID != "" {
			t.Errorf("unreadable inline: %v, %v", row, err)
		}
	}
}

func TestRecordingDeniesPartialOrDeletedAudio(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	s := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	if _, err := b.Raw.Doc("users/"+ownerID+"/deleted_conversations/gone").Set(t.Context(), map[string]any{"deleted": true}); err != nil {
		t.Fatal(err)
	}
	for key, value := range map[string]any{
		"v3_audio_erased": true, "v3_audio_purge_pending": true,
		"claims":        []any{map[string]any{"conversation_id": "gone"}},
		"deleted_spans": []any{map[string]any{"start": "2026-01-02T00:00:00Z", "end": "2026-01-02T01:00:00Z"}},
	} {
		seedDetail(t, b, "note", map[string]any{"recording": true, key: value})
		if _, err := s.Recording(t.Context(), call, "note"); !errors.Is(err, ErrMissing) {
			t.Errorf("%s: %v", key, err)
		}
	}
	seedDetail(t, b, "note", map[string]any{"recording": true})
	if found, err := s.Recording(t.Context(), call, "note"); found || !errors.Is(err, ErrUnsupported) {
		t.Fatalf("no bucket: %t %v", found, err)
	}
}

func TestProviderProjection(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	seedDetail(t, b, "note", nil)
	for id, start := range map[string]int{"a": 3, "b": 1} {
		row := map[string]any{"id": id, "text": "words", "start": start, "end": start + 1, "is_user": false,
			"stt_provider": "soniox", "speech_profile_processed": false, "audio_capture_start": 42,
			"translations": []any{map[string]any{"lang": "es", "text": "palabras", "extra": "private"}}}
		if _, err := b.Raw.Doc("users/"+ownerID+"/conversations/note/soniox_streaming/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	got, err := store.Transcripts(t.Context(), apitest.CallForTest(t, ownerID), conversations.DetailRead{ID: "note"})
	if err != nil || len(got["soniox"]) != 2 {
		t.Fatalf("transcripts: %v %s", err, got)
	}
	var first map[string]any
	if err := json.Unmarshal(got["soniox"][0], &first); err != nil {
		t.Fatal(err)
	}
	translations, ok := first["translations"].([]any)
	if !ok || len(translations) != 1 {
		t.Fatalf("unexpected translations %v", first["translations"])
	}
	firstTranslation, ok := translations[0].(map[string]any)
	if !ok || len(firstTranslation) != 2 {
		t.Fatalf("unexpected translation %v", translations[0])
	}
	if first["id"] != "b" || first["original_text"] != "words" || first["stt_provider"] != "soniox" || first["speech_profile_processed"] != false || first["audio_capture_start"] != nil {
		t.Errorf("unexpected segment %v", first)
	}
}
