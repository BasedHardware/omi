package sessionprivacy

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"net/http"
	"strings"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"
)

type Staging struct {
	Objects           *gcs.ObjectsService
	Bucket, Namespace string
}

// Remove addresses only the session staging subtree. A chunk key comes from the
// owner's SQL rows and narrows a conversation purge to that chunk's versions.
func (s Staging) Remove(ctx context.Context, uid, chunk string) error {
	if !ValidID(uid) || s.Objects == nil || !ValidID(s.Bucket) ||
		!ValidID(s.Namespace) || !strings.HasPrefix(s.Namespace, "batch_pipeline_") {
		return errors.New("invalid session staging scope")
	}
	prefix := fmt.Sprintf("batch-pipeline/%s/owners/%x/sessions/", s.Namespace, sha256.Sum256([]byte(uid)))
	if chunk != "" {
		if len(chunk) != 64 || strings.Trim(chunk, "0123456789abcdef") != "" {
			return errors.New("invalid session staging chunk")
		}
		prefix += chunk + "/"
	}
	for {
		gone, err := s.deletePage(ctx, prefix)
		if err != nil || gone {
			return err
		}
	}
}

func (s Staging) deletePage(ctx context.Context, prefix string) (bool, error) {
	token := ""
	for {
		page, err := s.Objects.List(s.Bucket).Prefix(prefix).Versions(true).PageToken(token).
			MaxResults(100).Fields("items(name,generation)", "nextPageToken").Context(ctx).Do()
		if err != nil {
			return false, errors.New("list session staging versions")
		}
		for _, object := range page.Items {
			if object == nil || object.Generation <= 0 || !strings.HasPrefix(object.Name, prefix) {
				return false, errors.New("invalid session staging listing")
			}
			err := s.Objects.Delete(s.Bucket, object.Name).Generation(object.Generation).
				IfGenerationMatch(object.Generation).Context(ctx).Do()
			if response, ok := errors.AsType[*googleapi.Error](err); ok && response.Code == http.StatusNotFound {
				continue
			}
			if err != nil {
				return false, errors.New("delete session staging version")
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
