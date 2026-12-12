package chatextrasstore

import (
	"context"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// CachedMedia wraps a six-day V4 signer. The upload port returns canonical relative paths.
type CachedMedia struct {
	chatextras.Media
	Redis  *redisx.Client
	Bucket string
}

func (m CachedMedia) key(uid, path string) string {
	if m.Bucket == "" || uid == "" || strings.ContainsAny(uid, "/\\\x00") || !strings.HasPrefix(path, uid+"/") || strings.ContainsAny(path, "\\\x00") {
		return ""
	}
	for part := range strings.SplitSeq(path, "/") {
		if part == "" || part == "." || part == ".." {
			return ""
		}
	}
	return "urls:chat_files/" + m.Bucket + "/" + path
}

// Sign reuses a signature only while at least 48 hours remain.
func (m CachedMedia) Sign(ctx context.Context, c apix.Call, path string) (string, error) {
	k := m.key(c.Tenant(), path)
	if k == "" {
		return "", nil
	}
	const read = `if redis.call('TTL',KEYS[1]) >= 172800 then return redis.call('GET',KEYS[1]) end return ''`
	if v, err := m.Redis.Do(ctx, "EVAL", read, "1", k); err == nil && v.Str != "" {
		return v.Str, nil
	}
	url, err := m.Media.Sign(ctx, c, path)
	if err != nil {
		return "", err
	}
	if url != "" {
		m.cache(ctx, k, url)
	}
	return url, nil
}

// Delete evicts the corresponding signature after removing uncommitted objects.
func (m CachedMedia) Delete(ctx context.Context, c apix.Call, u chatextras.Upload) error {
	if err := m.Media.Delete(ctx, c, u); err != nil {
		return err
	}
	if k := m.key(c.Tenant(), u.Thumbnail); k != "" {
		_, err := m.Redis.Do(ctx, "DEL", k)
		return err
	}
	return nil
}

func (m CachedMedia) cache(ctx context.Context, key, url string) {
	// A cache failure cannot make the signed response unusable.
	if _, err := m.Redis.Do(ctx, "SET", key, url, "EX", "518399"); err != nil {
		return
	}
}
