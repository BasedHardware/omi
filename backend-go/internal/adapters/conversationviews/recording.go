package conversationviews

import (
	"context"
	"errors"

	"google.golang.org/api/googleapi"
	"google.golang.org/api/storage/v1"
)

// RecordingBucket checks the existing per-owner WAV object's metadata.
type RecordingBucket struct {
	Storage *storage.Service
	Bucket  string
}

// Exists checks the configured bucket without downloading media.
func (b RecordingBucket) Exists(ctx context.Context, owner, id string) (bool, error) {
	_, err := b.Storage.Objects.Get(b.Bucket, owner+"/"+id+".wav").Fields("name").Context(ctx).Do()
	if err == nil {
		return true, nil
	}
	var response *googleapi.Error
	if errors.As(err, &response) && response.Code == 404 {
		return false, nil
	}
	if ctx.Err() != nil {
		return false, ctx.Err()
	}
	return false, ErrUnsupported
}
