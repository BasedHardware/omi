package screenframestore

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Approved is the owner renderer's V4 signer and URL cache.
type Approved struct {
	SignURL func(context.Context, string, time.Duration) (string, error)
	Remove  func(context.Context, string, string) error
	Cache   *redisx.Client
	Clock   clock.Clock
}

func paths(owner, conversation, id string) (string, string) {
	stem := owner + "/" + conversation + "/" + id
	return stem + ".jpg", stem + "_thumb.jpg"
}

// Sign retains each URL's own lifetime, including the shorter cached lifetime.
func (a *Approved) Sign(ctx context.Context, c apix.Call, o screenframes.Object) (screenframes.SignedPair, error) {
	var p screenframes.SignedPair
	if o.Owner != c.Tenant() || !screenframes.Opaque(o.Owner) || !screenframes.Opaque(o.Conversation) || !screenframes.Opaque(o.Key) {
		return p, errors.New("invalid frame object")
	}
	full, thumb := paths(o.Owner, o.Conversation, o.Key)
	var err error
	p.Content, p.ContentExpires, err = a.url(ctx, c, full)
	if err == nil {
		p.Thumbnail, p.ThumbnailExpires, err = a.url(ctx, c, thumb)
	}
	return p, err
}

func (a *Approved) url(ctx context.Context, c apix.Call, path string) (string, time.Time, error) {
	if err := c.Err(); err != nil {
		return "", time.Time{}, err
	}
	now := a.Clock.Now().UTC()
	key := "urls:" + path
	cached, found, err := a.Cache.Get(ctx, key)
	if err != nil {
		return "", time.Time{}, err
	}
	if found && cached != "" {
		ttl, _, _, ttlErr := a.Cache.TTL(ctx, key)
		if ttlErr != nil {
			return "", time.Time{}, ttlErr
		}
		if ttl >= 15*time.Minute {
			return cached, now.Add(ttl), nil
		}
	}
	url, err := a.SignURL(ctx, path, time.Hour)
	if err != nil {
		return "", time.Time{}, err
	}
	if cacheErr := a.Cache.SetEX(ctx, key, url, time.Hour-time.Second); cacheErr != nil {
		return url, now.Add(time.Hour), c.Err()
	}
	return url, now.Add(time.Hour), nil
}

func (s Store) drain(ctx context.Context, c apix.Call, bucket string) {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	rows, err := s.Docs.ScanCollection(ctx, docstore.GroupScan{Collection: cleanupCollection, Filters: []docstore.Filter{filter("bucket", "==", bucket)}, Fields: []string{"uid", "conversation_id", "frame_id"}, Limit: 5})
	if err != nil {
		return
	}
	for _, r := range rows {
		if c.Err() != nil || ctx.Err() != nil {
			return
		}
		if err = s.clean(ctx, c, bucket, r); err != nil {
			continue
		}
	}
}

func (s Store) clean(ctx context.Context, c apix.Call, bucket string, r docstore.ScanRow) error {
	uid, conv, id := text(r.Fields, "uid"), text(r.Fields, "conversation_id"), text(r.Fields, "frame_id")
	if !screenframes.Opaque(uid) || !screenframes.Opaque(conv) || !screenframes.Opaque(id) {
		return screenframes.ErrConflict
	}
	receipt := strings.TrimPrefix(r.Path, cleanupCollection+"/")
	if receipt != bucketKey(bucket)+"__"+id {
		return screenframes.ErrConflict
	}
	ref, err := docstore.Doc(cleanupCollection, receipt)
	if err != nil {
		return err
	}
	if err = s.Approved.erase(ctx, bucket, uid, conv, id); err != nil {
		return err
	}
	// A replacement receipt must survive a concurrent drain.
	if err = c.Err(); err != nil {
		return err
	}
	return s.Docs.Fenced(ctx, sharedLive{owner: uid, canceled: ctx.Err}, uid, func(tx *docstore.Tx) error {
		var row map[string]any
		version, readErr := tx.GetVersion(ref, &row)
		if readErr != nil || !version.Equal(r.UpdateTime) {
			return readErr
		}
		return tx.Delete(ref)
	})
}

func (a *Approved) erase(ctx context.Context, bucket, owner, conv, id string) error {
	if !screenframes.Opaque(bucket) || !screenframes.Opaque(owner) || !screenframes.Opaque(conv) || !screenframes.Opaque(id) {
		return screenframes.ErrScreenshotState
	}
	full, thumb := paths(owner, conv, id)
	err := a.Remove(ctx, bucket, full)
	if err == nil {
		err = a.Remove(ctx, bucket, thumb)
	}
	_, evictErr := a.Cache.Del(ctx, "urls:"+full, "urls:"+thumb)
	return errors.Join(err, evictErr)
}
