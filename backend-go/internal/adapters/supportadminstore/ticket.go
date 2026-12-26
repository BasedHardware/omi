package supportadminstore

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"log/slog"

	"google.golang.org/api/googleapi"
	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/api/supportadmin"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// TicketObjects is bound to the private cloud sync bucket.
type TicketObjects struct {
	Objects *gcs.ObjectsService
	Bucket  string
}

// Open checks existence before requesting the payload, as the Python storage client does.
func (s TicketObjects) Open(ctx context.Context, c apix.Call, path string) (io.ReadCloser, error) {
	if c.Principal().Class != apix.AuthAdminKey || c.Err() != nil {
		return nil, supportadmin.ErrNotFound
	}
	_, err := s.Objects.Get(s.Bucket, path).Fields("name").Context(ctx).Do()
	if err != nil {
		if status, ok := errors.AsType[*googleapi.Error](err); ok && status.Code == 404 {
			return nil, supportadmin.ErrNotFound
		}
		return nil, err
	}
	resp, err := s.Objects.Get(s.Bucket, path).Context(ctx).Download()
	if err != nil {
		return nil, err
	}
	return resp.Body, nil
}

// ReadTicket reads the index once and accepts only its canonical owner-bound path.
func (s *DiagnosticsStore) ReadTicket(ctx context.Context, c apix.Call, ticket string) (map[string]any, error) {
	var index struct {
		UID  string `json:"uid"`
		Path string `json:"path"`
	}
	if err := s.readJSON(ctx, c, indexPath(ticket), 4096, &index); err != nil {
		return nil, err
	}
	uid, ok := supportadmin.ParseTarget(index.UID)
	if !ok {
		return nil, supportadmin.ErrNotFound
	}
	bundle, err := s.readBundle(ctx, c, uid, ticket, index.UID, index.Path)
	if err != nil {
		return nil, err
	}
	slog.InfoContext(ctx, "device diagnostics read", "ticket_hash", fmt.Sprintf("%x", sha256.Sum256([]byte(ticket)))[:12])
	return bundle, nil
}
