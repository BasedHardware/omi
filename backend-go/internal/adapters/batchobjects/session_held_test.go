package batchobjects

import (
	"crypto/sha256"
	"errors"
	"testing"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue/queuetest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestHeldAudioOnlyReadableByOwningChunk(t *testing.T) {
	a := queuetest.Admitting(t, "owner")
	key := session.Key("owner", 1, sha256.Sum256([]byte("piece")))
	objects := SessionObjects{Bucket: "fixture", Namespace: "batch_pipeline_dev"}
	name := heldPrefix(objects.audioName(a, key))
	objects.Objects = &gcs.ObjectsService{}
	ref := session.ObjectRef{URI: "gs://fixture/" + name, Generation: 9}
	if loc, err := objects.reference(a, key, ref, false); err != nil || loc.name != name {
		t.Fatal("held reference", err)
	}
	for _, other := range []session.IdempotencyKey{session.OriginalKey("upload", 1), session.Key("owner", 2, sha256.Sum256([]byte("piece")))} {
		if _, err := objects.reference(a, other, ref, false); !errors.Is(err, ErrObjectRef) {
			t.Fatal("wrong chunk", err)
		}
	}
	if _, err := objects.reference(queuetest.Admitting(t, "other"), key, ref, false); !errors.Is(err, ErrObjectRef) {
		t.Fatal("wrong owner", err)
	}
	if err := objects.Delete(t.Context(), a, key, ref); !errors.Is(err, ErrObjectRef) {
		t.Fatal("ungated delete", err)
	}
}
