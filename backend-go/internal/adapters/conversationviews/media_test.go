package conversationviews

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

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
		if rows, err := store.Photos(t.Context(), call, "note"); len(rows) != 0 || !errors.Is(err, ErrMissing) {
			t.Errorf("%s photos: %v", key, err)
		}
		if rows, err := store.Transcripts(t.Context(), call, "note"); len(rows) != 0 || !errors.Is(err, ErrMissing) {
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

func TestProviderLinesOfAConversationThatNamesDeletedOnes(t *testing.T) {
	t.Parallel()
	b := docstoretest.Open(t)
	store := New(b.Store, crypt.New(""))
	call := apitest.CallForTest(t, ownerID)
	at := time.Date(2026, time.January, 2, 3, 4, 5, 0, time.UTC)
	for name, c := range map[string]struct {
		mark any
		want int
	}{
		"none":            {nil, 1},
		"lines":           {[]any{map[string]any{"ids": []any{"line"}}}, 0},
		"time":            {[]any{map[string]any{"conversation_id": "gone", "start": at, "end": at.Add(time.Minute)}}, 0},
		"time in text":    {[]any{map[string]any{"conversation_id": "gone", "start": "2026-01-02T03:04:05Z", "end": "2026-01-02T03:05:05Z"}}, 1},
		"nothing in time": {[]any{map[string]any{"conversation_id": "gone", "start": at, "end": at}}, 1},
	} {
		seedDetail(t, b, "note", map[string]any{"v3_beside_unmarked": c.mark})
		if _, err := b.Raw.Doc("users/"+ownerID+"/conversations/note/deepgram_streaming/one").Set(t.Context(), map[string]any{
			"id": "one", "text": "synthetic", "start": 0.0, "end": 1.0, "is_user": false,
		}); err != nil {
			t.Fatal(err)
		}
		all, err := store.Transcripts(t.Context(), call, "note")
		if err != nil || len(all) != 5 || len(all["deepgram"]) != c.want {
			t.Errorf("%s: %+v, %v", name, all, err)
		}
		for provider, lines := range all {
			if lines == nil {
				t.Errorf("%s: %s is null on the wire", name, provider)
			}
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
