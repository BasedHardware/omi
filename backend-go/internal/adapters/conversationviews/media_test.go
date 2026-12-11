package conversationviews

import (
	"context"
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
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
	call := apix.CallForTest(t, apix.TestCall{Principal: apix.Principal{Class: apix.AuthNone}})
	seedDetail(t, b, "note", map[string]any{"visibility": "public"})
	if _, err := store.Shared(t.Context(), call, "note"); err != nil {
		t.Fatal(err)
	}
	seedDetail(t, b, "note", map[string]any{"visibility": "private"})
	if row, err := store.Shared(t.Context(), call, "note"); row.ID != "" || !errors.Is(err, conversations.ErrPrivate) {
		t.Fatalf("revoked share returned an unexpected result: %+v, %v", row, err)
	}
}
