package appsstore

import (
	"context"
	"errors"
	"net/url"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/appscatalog"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// PublicApp applies marketplace visibility before decoding. Consent always
// checks the creator afresh, even if the listing snapshot is still warm.
func (s *Store) PublicApp(ctx context.Context, c apix.Call, id string) (appscatalog.App, bool, error) {
	var zero appscatalog.App
	if err := c.Err(); err != nil {
		return zero, false, err
	}
	ref, err := docstore.Doc(appsCollection, id)
	if errors.Is(err, docstore.ErrPath) {
		return zero, false, nil
	}
	if err != nil {
		return zero, false, err
	}
	var row map[string]any
	found, err := s.docs.ReadGlobal(ctx, ref, &row)
	if err != nil || !found || row["approved"] != true || appscatalog.Present(row["private"]) {
		return zero, false, err
	}
	if uid, ok := row["uid"].(string); ok && strings.TrimSpace(uid) != "" {
		marker, err := s.docs.ReadDeletionMarker(ctx, uid)
		if blocked := err != nil || docstore.Blocks(marker != nil, marker[markerStatusField]); blocked {
			return zero, false, nil
		}
	}
	app, valid := appscatalog.BuildApp(appscatalog.Redact(row))
	if ext := app.Integration; ext != nil && ext.AppHomeURL != nil && !webAddress(*ext.AppHomeURL) {
		ext.AppHomeURL = nil
	}
	return app, valid, nil
}

func webAddress(value string) bool {
	u, err := url.Parse(strings.TrimLeft(value, " \r\n\t"))
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" {
		return false
	}
	if u.Port() == "" {
		return true
	}
	port, err := strconv.ParseUint(u.Port(), 10, 16)
	return err == nil && port != 0
}
