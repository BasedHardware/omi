package screenframestore

import (
	"bytes"
	"context"
	"errors"
	"net/http"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

// A deletion marker counts under the document id and under the stored id, also while the row is there.
func TestDeletedConversationHasNoFrames(t *testing.T) {
	t.Parallel()
	for _, marker := range []string{"note", "older-note"} {
		t.Run(marker, func(t *testing.T) {
			t.Parallel()
			r := makeRig(t)
			conv := "users/" + testOwner + "/conversations/note"
			r.seed(t, conv, map[string]any{"id": "older-note"})
			r.seed(t, conv+"/screen_frames/frame-one", map[string]any{
				"id": "frame-one", "role": "banner", "captured_at": r.store.Clock.Now(), "storage_bucket": testBucket,
			})
			frame := createFrame(t, r)
			base := "/v1/frame-requests/" + frame.ID
			r.want(t, http.MethodPost, base+"/state", testOwner, `{"device_id":"desktop","state":"claimed"}`, http.StatusOK)
			uploadFrame(t, r, base)
			r.want(t, http.MethodGet, "/v1/conversations/note/screenshots", testOwner, "", http.StatusOK)

			r.seed(t, "users/"+testOwner+"/deleted_conversations/"+marker, map[string]any{"conversation_id": marker})
			r.want(t, http.MethodGet, "/v1/conversations/note/screenshots", testOwner, "", http.StatusNotFound)
			r.want(t, http.MethodDelete, "/v1/conversations/note/screenshots/frame-one", testOwner, "", http.StatusNotFound)
			r.want(t, http.MethodPost, base+"/promote", testOwner, `{"device_id":"desktop","conversation_id":"note"}`, http.StatusNotFound)
			if err := r.store.SetSharing(t.Context(), apitest.CallForTest(t, testOwner), "note", true); err == nil {
				t.Error("a deleted conversation was shared")
			}
			if r.bench.Exists(t, conv+"/photos/"+frame.ID) || !r.bench.Exists(t, conv+"/screen_frames/frame-one") {
				t.Error("a refused request changed the conversation")
			}
		})
	}
}

func TestDeletedConversationHasNoPhotoAndNoSharedFrames(t *testing.T) {
	t.Parallel()
	r := makeRig(t)
	conv := "users/" + testOwner + "/conversations/note"
	r.seed(t, conv, map[string]any{"id": "note", "owner_uid": testOwner, "visibility": "shared"})
	r.seed(t, conv+"/screen_frames/frame-one", map[string]any{
		"id": "frame-one", "role": "banner", "captured_at": r.store.Clock.Now(), "storage_bucket": testBucket,
	})
	r.seed(t, conv+"/photos/photo", map[string]any{"id": "photo", "storage_id": permanentKey("photo"), "content_type": "image/png"})
	call := apitest.CallForTest(t, testOwner)
	if _, _, err := r.store.Photo(t.Context(), call, "note", "photo"); err != nil {
		t.Fatal(err)
	}
	const shared = "/v1/conversations/note/shared/screenshots"
	if out := r.want(t, http.MethodGet, shared, "", "", http.StatusOK); !strings.Contains(string(out), "https://screenshots.invalid/") {
		t.Fatalf("shared screenshot missing: %s", out)
	}
	r.seed(t, "users/"+testOwner+"/deleted_conversations/note", map[string]any{"conversation_id": "note"})
	if _, _, err := r.store.Photo(t.Context(), call, "note", "photo"); !errors.Is(err, screenframes.ErrMissing) {
		t.Errorf("photo of a deleted conversation: %v", err)
	}
	if out := r.want(t, http.MethodGet, shared, "", "", http.StatusOK); !bytes.Contains(out, []byte(`"banner":null`)) {
		t.Errorf("shared screenshot of a deleted conversation: %s", out)
	}
}

// The context ends after the row is read, so the marker is unknown: neither an answer nor a 404.
func TestUnreadMarkerIsNotAnAnswer(t *testing.T) {
	r := makeRig(t)
	r.seed(t, "users/"+testOwner+"/conversations/note", map[string]any{"id": "note"})
	host := os.Getenv(docstoretest.HostEnv)
	t.Setenv(docstoretest.HostEnv, "")
	project := strings.Split(r.bench.Raw.Doc("users/"+testOwner).Path, "/")[1]
	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()
	store, err := docstore.Open(t.Context(), docstore.Config{Project: project, Emulator: host}, docstore.Accounting{
		Enabled: func(context.Context) bool { return true },
		Read: func(collection, _, _ string, _ int) {
			if collection == "users/conversations" {
				cancel()
			}
		},
		Write: func(string, string, string) {},
	})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if closeErr := store.Close(); closeErr != nil {
			t.Error(closeErr)
		}
	})
	_, err = Store{Docs: store, Clock: r.store.Clock}.FrameSet(ctx, apitest.CallForTest(t, testOwner), "note", "", false)
	if err == nil || errors.Is(err, screenframes.ErrMissing) {
		t.Fatalf("an unread marker answered %v", err)
	}
}
