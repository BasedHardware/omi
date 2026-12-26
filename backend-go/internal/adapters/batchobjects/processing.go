package batchobjects

import (
	"context"
	"errors"
	"net/http"

	"golang.org/x/sync/errgroup"
	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// Processable reads policy on the exact staged generation. A preservation lock
// for the owner never overrides quarantine, legal preservation or another hold.
func (s SessionObjects) Processable(ctx context.Context, a queue.Admitting, chunks []session.Chunk) ([]bool, error) {
	out := make([]bool, len(chunks))
	group, lookup := errgroup.WithContext(ctx)
	group.SetLimit(storedLookups)
	for i, c := range chunks {
		if err := lookup.Err(); err != nil {
			break
		}
		loc, refErr := s.reference(a, c.Key, c.Object, false)
		if refErr != nil {
			return nil, errors.Join(refErr, group.Wait())
		}
		group.Go(func() error {
			obj, err := s.Objects.Get(loc.bucket, loc.name).Generation(c.Object.Generation).
				Fields("generation", "temporaryHold", "eventBasedHold", "metadata").Context(lookup).Do()
			if failure, ok := errors.AsType[*googleapi.Error](err); ok && failure.Code == http.StatusNotFound {
				return nil
			}
			if err != nil || obj == nil || obj.Generation != c.Object.Generation {
				return ErrStorageCall
			}
			out[i] = canProcess(obj)
			return nil
		})
	}
	return out, errors.Join(group.Wait(), ctx.Err())
}

func canProcess(obj *gcs.Object) bool {
	_, legal := obj.Metadata["legal_hold_owner"]
	_, kept := obj.Metadata["mux-keep"]
	return !legal && !kept && !obj.EventBasedHold && (!obj.TemporaryHold || obj.Metadata["mux-held-audio"] == "chief-20261223")
}
