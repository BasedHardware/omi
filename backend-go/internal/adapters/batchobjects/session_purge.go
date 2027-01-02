package batchobjects

import (
	"context"
	"errors"
	"net/http"
	"strings"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"
)

// Keep storage errors identifiable without returning object paths or provider text.
var (
	ErrStagingList   = errors.New("list session staging versions")
	ErrStagingDelete = errors.New("delete session staging version")
	ErrStagingChunk  = errors.New("invalid session staging chunk")
)

// StagingExpired only lists versions. A missing card never authorizes a delete.
func (s SessionObjects) StagingExpired(ctx context.Context, uid, chunk string) (bool, error) {
	if chunk == "" {
		return false, ErrStagingChunk
	}
	return s.scanStaged(ctx, uid, chunk, nil, false)
}

// RemoveStaged addresses both chunk stores within the same erase gate. A chunk key comes from the
// owner's SQL rows and narrows a conversation purge to that chunk's versions.
// It stops cleanly once spent says so, and reports whether everything is gone.
func (s SessionObjects) RemoveStaged(ctx context.Context, uid, chunk string, spent func() bool) (bool, error) {
	return s.scanStaged(ctx, uid, chunk, spent, false)
}

// RemoveHeld leaves the staging source and shared originals untouched.
func (s SessionObjects) RemoveHeld(ctx context.Context, uid, chunk string, spent func() bool) (bool, error) {
	if chunk == "" {
		return false, ErrStagingChunk
	}
	return s.scanStaged(ctx, uid, chunk, spent, true)
}

func (s SessionObjects) scanStaged(ctx context.Context, uid, chunk string, spent func() bool, heldOnly bool) (bool, error) {
	if uid == "" || s.Objects == nil || s.Bucket == "" || strings.Contains(s.Bucket, "/") ||
		!strings.HasPrefix(s.Namespace, "batch_pipeline_") || strings.Contains(s.Namespace, "/") {
		return false, errors.New("invalid session staging scope")
	}
	prefix := s.sessionOwnerRoot(uid)
	if chunk != "" {
		if len(chunk) != 64 || strings.Trim(chunk, "0123456789abcdef") != "" {
			return false, ErrStagingChunk
		}
		prefix += chunk + "/"
	}
	roots := []string{prefix, heldPrefix(prefix)}
	if heldOnly {
		roots = roots[1:]
	}
	for _, root := range roots {
		for {
			gone, err := s.deletePage(ctx, root, spent)
			if err != nil || !gone && (spent == nil || spent()) {
				return false, err
			}
			if gone {
				break
			}
		}
	}
	return true, nil
}

func (s SessionObjects) deletePage(ctx context.Context, prefix string, spent func() bool) (bool, error) {
	token := ""
	for {
		page, err := s.Objects.List(s.Bucket).Prefix(prefix).Versions(true).PageToken(token).
			MaxResults(100).Fields("items(name,generation)", "nextPageToken").Context(ctx).Do()
		if err != nil {
			return false, ErrStagingList
		}
		for _, object := range page.Items {
			if spent == nil || spent() {
				return false, nil
			}
			if err := s.deleteVersion(ctx, prefix, object); err != nil {
				return false, err
			}
		}
		if len(page.Items) != 0 {
			// Restart the listing after deletes so a changing page token cannot skip versions.
			return false, nil
		}
		if page.NextPageToken == "" {
			return true, nil
		}
		if page.NextPageToken == token {
			return false, errors.New("repeated session staging page token")
		}
		token = page.NextPageToken
	}
}

func (s SessionObjects) deleteVersion(ctx context.Context, prefix string, object *gcs.Object) error {
	if object == nil || object.Generation <= 0 || !strings.HasPrefix(object.Name, prefix) {
		return errors.New("invalid session staging listing")
	}
	err := s.Objects.Delete(s.Bucket, object.Name).Generation(object.Generation).
		IfGenerationMatch(object.Generation).Context(ctx).Do()
	if response, ok := errors.AsType[*googleapi.Error](err); ok && response.Code == http.StatusNotFound {
		return nil
	}
	if err != nil {
		return ErrStagingDelete
	}
	return nil
}
