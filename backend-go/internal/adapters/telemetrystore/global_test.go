package telemetrystore

import (
	"errors"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestGlobalReadAllowlist(t *testing.T) {
	t.Parallel()
	s := Store{docs: &docstore.Store{}}
	for _, collection := range []string{"users", "analytics", "feedback_events", "other"} {
		if _, _, err := s.global(t.Context(), collection, "id"); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("get %s: %v", collection, err)
		}
		if _, err := s.collection(t.Context(), docstore.GroupScan{Collection: collection, Fields: []string{"id"}, Limit: 1}); !errors.Is(err, docstore.ErrPath) {
			t.Errorf("scan %s: %v", collection, err)
		}
	}
	if _, _, err := s.global(t.Context(), csatConfigCollection, "private"); !errors.Is(err, docstore.ErrPath) {
		t.Errorf("unexpected config: %v", err)
	}
}
