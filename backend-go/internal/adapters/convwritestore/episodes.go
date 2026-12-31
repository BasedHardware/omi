package convwritestore

import (
	"context"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// Episodes shares the live route's marker caches and admission logic without
// marking old episode clients as v3 capable or reading a conversation.
type Episodes struct {
	Polls      *Polls
	FirstBuild string
	Observe    func(endpoint, channel, version, v3 string)
}

// EpisodeCall records the dependency even when the route answers 404 or 422.
func (e Episodes) EpisodeCall(ctx context.Context, c apix.Call, path, channel, build string) {
	s := e.Polls
	beta, err := s.noteBeta(ctx, c, channel == "beta")
	if err != nil {
		return
	}
	enabled := false
	uid := c.Tenant()
	err = s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		enabled, _ = s.Admission(ctx, tx, uid, s.Clock.Now(), beta, false, false)
		return nil
	})
	if e.Observe != nil {
		e.Observe(path, channel, buildBucket(build, e.FirstBuild), strconv.FormatBool(err == nil && enabled))
	}
}

func buildBucket(raw, boundary string) string {
	n, err := strconv.ParseUint(strings.TrimSpace(raw), 10, 64)
	first, bad := strconv.ParseUint(strings.TrimSpace(boundary), 10, 64)
	if err != nil || bad != nil || first == 0 || n == 0 {
		return "unknown"
	}
	if n >= first {
		return "v3_capable"
	}
	return "pre_v3"
}
