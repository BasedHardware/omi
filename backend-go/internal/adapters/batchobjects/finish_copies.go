package batchobjects

import (
	"context"
	"errors"
	"net/http"

	"golang.org/x/sync/errgroup"
	"google.golang.org/api/googleapi"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// FinishCopies checks exact generations without fetching audio. A hold or
// incomplete metadata stops the check. Only an explicit absence means missing.
type FinishCopies struct{ SessionObjects }

// Stored checks each exact generation without downloading audio. Only an explicit absence returns false without an error.
func (s FinishCopies) Stored(ctx context.Context, a queue.Admitting, chunks []session.Chunk) ([]bool, error) {
	out := make([]bool, len(chunks))
	group, work := errgroup.WithContext(ctx)
	group.SetLimit(8)
	for i, c := range chunks {
		loc, err := s.reference(a, c.Key, c.Object, false)
		if err != nil {
			return nil, errors.Join(err, group.Wait())
		}
		group.Go(func() error {
			if err := work.Err(); err != nil {
				return err
			}
			v, err := s.Objects.Get(loc.bucket, loc.name).Generation(c.Object.Generation).
				Fields("generation", "size", "temporaryHold", "eventBasedHold", "timeDeleted", "softDeleteTime").Context(work).Do()
			if e, ok := errors.AsType[*googleapi.Error](err); ok && e.Code == http.StatusNotFound {
				return nil
			}
			if err != nil || v == nil || v.Generation != c.Object.Generation || v.Size == 0 || v.TemporaryHold || v.EventBasedHold || v.TimeDeleted != "" || v.SoftDeleteTime != "" {
				return ErrStorageCall
			}
			out[i] = true
			return nil
		})
	}
	return out, group.Wait()
}
