package voiceproxystore

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Releases reads the global desktop_releases collection.
type Releases struct {
	docs     *docstore.Store
	rejected func()
}

// NewReleases accepts a callback for each malformed document skipped.
func NewReleases(docs *docstore.Store, rejected func()) (*Releases, error) {
	if docs == nil || rejected == nil {
		return nil, errors.New("voiceproxystore: missing release dependencies")
	}
	return &Releases{docs: docs, rejected: rejected}, nil
}

// Live scans each request so a rollback is visible immediately.
func (r *Releases) Live(ctx context.Context, call apix.Call) ([]voiceproxy.Release, error) {
	if err := call.Err(); err != nil {
		return nil, err
	}
	const pageSize = 500
	var after docstore.ScanRow
	live := make([]voiceproxy.Release, 0)
	for {
		rows, err := r.docs.DesktopReleases(ctx, pageSize, after)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			release, isLive, valid := decodeRelease(row.Fields)
			if !valid {
				r.rejected()
			} else if isLive {
				live = append(live, release)
			}
		}
		if len(rows) < pageSize {
			return live, ctx.Err()
		}
		after = rows[len(rows)-1]
	}
}
